"""The summaries pass, on real rows of a `_test` database and a stand-in
for the provider.

The provider is never reached: a mock transport answers for each video
what the test says. Every scenario of the pass's requirements — the
ceilings, the budget, the 429, the halt, a failure and the second one,
refusals, the record of a run — is answered on rows: what a run asks
for, what stops it, and how each stop is recorded.
"""

import re
from datetime import datetime, timedelta
from typing import Any

import httpx
import pytest
from sqlalchemy import select
from yt_summaries_fakes import (
    KEY,
    MODEL,
    NOW,
    RUSSIAN,
    Pace,
    Provider,
    answered,
    refused,
    use_provider,
)
from yt_summaries_seed import (
    DAY,
    HOUR,
    LATER,
    READ_AT,
    SILENCE,
    ask_for,
    record,
    reread,
    runs,
    seed,
    seed_video,
    summary,
    written,
)
from ytfakes import video_id

from itgraph.config import settings
from itgraph.db.models import (
    YtSubtitleKind,
    YtSubtitleLang,
    YtSummaryRunOutcome,
    YtUrgentVideo,
)
from itgraph.db.session import Database
from itgraph.db.yt_subtitles import enqueue_urgent
from itgraph.db.yt_summaries import asked_in_last_day, record_run, resume
from itgraph.db.yt_videos import YtVideoLookupError
from itgraph.yt.summaries import NoKey
from itgraph.yt.summaries_pass import (
    RunSummary,
    run_summaries,
    summarize_video,
)

COMPLETE = YtSummaryRunOutcome.COMPLETE
RATE_LIMITED = YtSummaryRunOutcome.RATE_LIMITED
HALTED = YtSummaryRunOutcome.HALTED
FAILED = YtSummaryRunOutcome.FAILED

EN = YtSubtitleLang.EN
RU = YtSubtitleLang.RU
MINUTE = timedelta(minutes=1)

# What one answer names: the tokens the stand-in's answer carries.
TOKENS = 460


@pytest.fixture
def pace() -> Pace:
    return Pace()


@pytest.fixture
def provider(monkeypatch: pytest.MonkeyPatch) -> Provider:
    return use_provider(monkeypatch)


@pytest.fixture
def ceilings(monkeypatch: pytest.MonkeyPatch) -> None:
    """The ceilings as an operator raises them: the day's and the month's
    are open, where their defaults ask for nothing."""
    monkeypatch.setattr(settings, "youtube_summaries_daily_videos", 1_000)
    monkeypatch.setattr(
        settings, "youtube_summaries_monthly_tokens", 1_000_000
    )


async def _run(database: Database, pace: Pace, **options: Any) -> RunSummary:
    return await run_summaries(
        database, clock=pace.clock, sleep=pace.sleep, **options
    )


async def _videos(
    database: Database, *numbers: int, **video: Any
) -> list[str]:
    """Videos of the seed channel, the lowest number the longest, so that
    the due order is the order of the numbers, whatever else."""
    for number in numbers:
        await seed(
            database, number, minutes=10.0 + len(numbers) - number, **video
        )
    return [video_id(number) for number in numbers]


def _asked(provider: Provider) -> list[str]:
    """The videos asked for, in the order the provider saw them."""
    return [
        video_id(
            int(
                re.search(
                    r"Fake Video (\d+)", body["messages"][1]["content"]
                ).group(1)
            )
        )  # type: ignore[union-attr]
        for body in provider.sent()
    ]


async def _the_run(database: Database, number: int = 0) -> Any:
    recorded = await runs(database)
    assert len(recorded) > number
    return recorded[number]


# --- a run -----------------------------------------------------------------


async def test_a_run_asks_for_what_is_due_one_video_at_a_time(
    database: Database, provider: Provider, ceilings: None, pace: Pace
) -> None:
    videos = await _videos(database, 1, 2, 3)
    provider.answers = [answered(f"Summary {number}.") for number in (1, 2, 3)]

    summary_ = await _run(database, pace)

    assert summary_.outcome is COMPLETE
    assert (summary_.due, summary_.summarized, summary_.refused) == (3, 3, 0)
    # A list that ends inside the run's minutes says nothing of them.
    assert summary_.note is None
    assert _asked(provider) == videos
    # The gap between the end of one request and the start of the next:
    # before each video after the first.
    assert pace.slept == [1.0, 1.0]
    # What a video costs: one request, and the tokens its answer names.
    assert (summary_.requests, summary_.tokens) == (3, 3 * TOKENS)
    for number, video in enumerate(videos, start=1):
        row = await summary(database, video)
        assert row is not None and row.text == f"Summary {number}."
        assert (row.lang, row.track_read_at, row.summarizer_key) == (
            EN,
            READ_AT,
            MODEL,
        )
        read = await record(database, video)
        assert read is not None
        assert (read.failures, read.refused_at, read.last_attempt_at) == (
            0,
            None,
            NOW,
        )
    run = await _the_run(database)
    assert run.outcome is COMPLETE
    assert (
        run.videos_due,
        run.videos_summarized,
        run.videos_refused,
        run.requests,
        run.input_tokens,
        run.output_tokens,
    ) == (3, 3, 0, 3, 3 * 400, 3 * 60)
    assert (run.error, run.wait_until, run.resumed_at) == (None, None, None)
    assert (run.started_at, run.finished_at) == (NOW, NOW)


async def test_a_video_answered_in_two_texts_stores_both(
    database: Database, provider: Provider, ceilings: None, pace: Pace
) -> None:
    """The English summary as every answer's, and its Russian beside it;
    the line says nothing of a video stored in English alone."""
    video = await _videos(database, 1)
    provider.answers = [answered()]

    summary_ = await _run(database, pace)

    assert summary_.line() == (
        f"due 1, summarized 1, refused 0, requests 1, tokens {TOKENS}, complete"
    )
    row = await summary(database, video)
    assert row is not None
    assert (row.text, row.text_ru) == ("An invented summary.", RUSSIAN)


async def test_an_answer_with_no_divider_stores_both_texts_where_they_part(
    database: Database, provider: Provider, ceilings: None, pace: Pace
) -> None:
    """The shape the model gives a third of its answers: the English
    summary, a blank line, the Russian text. Stored as two texts, and not
    counted among the videos stored in English alone."""
    video = await _videos(database, 1)
    provider.answers = [answered(f"An invented summary.\n\n{RUSSIAN}")]

    summary_ = await _run(database, pace)

    assert summary_.line() == (
        f"due 1, summarized 1, refused 0, requests 1, tokens {TOKENS}, complete"
    )
    row = await summary(database, video)
    assert row is not None
    assert (row.text, row.text_ru) == ("An invented summary.", RUSSIAN)


async def test_the_line_counts_the_videos_stored_in_english_alone(
    database: Database, provider: Provider, ceilings: None, pace: Pace
) -> None:
    """An answer in English alone, with no divider: the video is
    summarized all the same, and counted for the line to say."""
    videos = await _videos(database, 1, 2, 3)
    provider.answers = [
        answered(),
        answered("An invented summary."),
        answered(),
    ]

    summary_ = await _run(database, pace)

    assert summary_.line() == (
        f"due 3, summarized 3, refused 0, requests 3, tokens {3 * TOKENS}, "
        "complete; 1 in english only"
    )
    stored = [await summary(database, video) for video in videos]
    assert [row.text_ru if row else None for row in stored] == [
        RUSSIAN,
        None,
        RUSSIAN,
    ]


async def test_a_summary_made_from_a_russian_track_is_not_one_in_english_alone(
    database: Database, provider: Provider, ceilings: None, pace: Pace
) -> None:
    """A Russian track's answer holds no second text, and is not counted."""
    await seed(database, 1, lang=RU)
    provider.answers = [answered("Выдуманная аннотация.")]

    summary_ = await _run(database, pace)

    assert summary_.line() == (
        f"due 1, summarized 1, refused 0, requests 1, tokens {TOKENS}, complete"
    )


async def test_a_request_carries_the_video_s_title_its_description_and_its_lines(
    database: Database, provider: Provider, ceilings: None, pace: Pace
) -> None:
    """And of a video with both tracks, the English track alone."""
    video = await seed(
        database, 1, title="An invented title", description="Chapters: none."
    )
    from yt_summaries_seed import store_track

    await store_track(
        database,
        video,
        lang=YtSubtitleLang.RU,
        lines=[{"start": 0, "duration": 10, "text": "Не отправляется."}],
        at=LATER,
    )
    provider.answers = [answered()]

    await _run(database, pace)

    content = provider.sent()[0]["messages"][1]["content"]
    assert content == (
        "Title: An invented title\n"
        "\n"
        "Description:\n"
        "Chapters: none.\n"
        "\n"
        "Subtitles:\n"
        "An invented line.\n"
        "Another, to have two."
    )
    row = await summary(database, video)
    assert row is not None and (row.lang, row.track_read_at) == (EN, READ_AT)


async def test_a_run_is_recorded_once_at_its_end(
    database: Database, provider: Provider, ceilings: None, pace: Pace
) -> None:
    await _videos(database, *range(1, 13))
    provider.answers = [answered()]

    summary_ = await _run(database, pace)

    assert (summary_.due, summary_.summarized) == (12, 12)
    run = await _the_run(database)
    assert len(await runs(database)) == 1
    assert run.outcome is COMPLETE
    assert (
        run.videos_due,
        run.videos_summarized,
        run.requests,
        run.input_tokens + run.output_tokens,
    ) == (12, 12, 12, 12 * TOKENS)


async def test_a_run_killed_before_its_end_leaves_no_row(
    database: Database, provider: Provider, ceilings: None, pace: Pace
) -> None:
    videos = await _videos(database, 1, 2)
    provider.answers = [answered(), RuntimeError("killed")]

    with pytest.raises(RuntimeError, match="killed"):
        await _run(database, pace)

    assert await runs(database) == []
    # The videos it summarized keep their summaries.
    assert await summary(database, videos[0]) is not None
    assert await summary(database, videos[1]) is None


# --- the ceilings ----------------------------------------------------------


async def test_with_both_ceilings_at_zero_nothing_is_asked_and_the_run_is_complete(
    database: Database, provider: Provider, pace: Pace
) -> None:
    await _videos(database, 1, 2)

    summary_ = await _run(database, pace)

    assert provider.requests == []
    assert (summary_.outcome, summary_.due) == (COMPLETE, 2)
    assert "the day's ceiling is spent" in summary_.line()
    assert "the month's budget is spent" in summary_.line()
    assert (await _the_run(database)).outcome is COMPLETE


async def test_nothing_is_asked_once_the_day_s_ceiling_is_spent(
    database: Database,
    provider: Provider,
    pace: Pace,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "youtube_summaries_daily_videos", 3)
    monkeypatch.setattr(
        settings, "youtube_summaries_monthly_tokens", 1_000_000
    )
    videos = await _videos(database, 1, 2, 3, 4, 5)
    async with database.session() as session:
        await ask_for(session, videos[:3], at=NOW)

    summary_ = await _run(database, pace)

    assert provider.requests == []
    assert (summary_.outcome, summary_.due, summary_.note) == (
        COMPLETE,
        5,
        "the day's ceiling is spent",
    )
    # Once those are more than 24 hours old, the day has room again: three
    # are asked for — the first three due, the ones asked before included,
    # since nothing came of their asking.
    pace.now = NOW + 25 * HOUR
    provider.answers = [answered()]
    summary_ = await _run(database, pace)

    assert _asked(provider) == videos[:3]
    assert (summary_.outcome, summary_.summarized) == (COMPLETE, 3)


async def test_a_run_is_bounded_and_the_next_run_takes_what_is_left(
    database: Database,
    provider: Provider,
    ceilings: None,
    pace: Pace,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "youtube_summaries_run_videos", 2)
    videos = await _videos(database, 1, 2, 3)
    provider.answers = [answered()]

    first = await _run(database, pace)
    pace.now = NOW + MINUTE
    second = await _run(database, pace)

    assert _asked(provider) == videos
    assert (first.summarized, second.summarized) == (2, 1)
    assert (first.outcome, second.outcome) == (COMPLETE, COMPLETE)


async def test_what_the_day_has_left_bounds_a_run(
    database: Database,
    provider: Provider,
    pace: Pace,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "youtube_summaries_daily_videos", 3)
    monkeypatch.setattr(
        settings, "youtube_summaries_monthly_tokens", 1_000_000
    )
    videos = await _videos(database, *range(1, 8))
    await written(database, videos[0], lang=EN, read_at=READ_AT)
    async with database.session() as session:
        await ask_for(session, videos[:1], at=NOW)
    provider.answers = [answered()]

    first = await _run(database, pace)
    pace.now = NOW + MINUTE
    second = await _run(database, pace)

    # Two: what the day had left after the one asked for before.
    assert _asked(provider) == videos[1:3]
    assert (first.summarized, first.outcome) == (2, COMPLETE)
    assert (second.requests, second.note) == (0, "the day's ceiling is spent")


class AnotherRun(Pace):
    """A pace under which another run asks for its videos the first time
    this one sleeps between two of its own."""

    def __init__(self, database: Database, videos: list[str]) -> None:
        super().__init__()
        self.database = database
        self.videos = videos
        self.asked = False

    async def sleep(self, seconds: float) -> None:
        await super().sleep(seconds)
        if not self.asked:
            self.asked = True
            async with self.database.session() as session:
                await ask_for(session, self.videos, at=self.now)


async def test_the_day_s_ceiling_is_read_again_before_every_video(
    database: Database,
    provider: Provider,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Room for three in the day: the run asks for two, and while it waits
    before the third another run — one by hand, say — asks for one more.
    The day is spent, and the third is not asked for."""
    monkeypatch.setattr(settings, "youtube_summaries_daily_videos", 3)
    monkeypatch.setattr(
        settings, "youtube_summaries_monthly_tokens", 1_000_000
    )
    videos = await _videos(database, 1, 2, 3, 4, 5)
    pace = AnotherRun(database, videos[3:4])
    provider.answers = [answered()]

    summary_ = await _run(database, pace)

    assert _asked(provider) == videos[:2]
    assert (summary_.outcome, summary_.summarized) == (COMPLETE, 2)
    assert summary_.note == "the day's ceiling is spent"
    async with database.session() as session:
        assert await asked_in_last_day(session, now=NOW) == 3


async def test_a_run_by_hand_is_bounded_by_its_limit_alone(
    database: Database, provider: Provider, pace: Pace
) -> None:
    """Under both ceilings at zero and past its minutes: at most three are
    asked for, and what is asked for counts towards the day's ceiling all
    the same."""
    await _videos(database, *range(1, 7))
    provider.answers = [answered()]
    # Each answer takes the clock an hour on: the minutes are spent before
    # the second video would be asked for.
    provider.takes = lambda: pace.move(60 * 60)

    summary_ = await _run(database, pace, limit=3)

    assert len(provider.requests) == 3
    assert summary_.summarized == 3
    assert summary_.note is None
    assert "summarized 3" in summary_.line()
    assert summary_.line().endswith("complete")
    async with database.session() as session:
        assert await asked_in_last_day(session, now=NOW) == 3


# --- the budget ------------------------------------------------------------


async def test_nothing_is_asked_once_the_month_s_budget_is_spent(
    database: Database,
    provider: Provider,
    pace: Pace,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "youtube_summaries_daily_videos", 1_000)
    monkeypatch.setattr(settings, "youtube_summaries_monthly_tokens", 1_000)
    # Thirty-one days on the video is past the horizon: the stock is on.
    monkeypatch.setattr(settings, "youtube_summaries_backfill_enabled", True)
    await _videos(database, 1)
    async with database.session() as session:
        from itgraph.db.yt_summaries import record_run

        await record_run(
            session,
            started_at=NOW - DAY,
            finished_at=NOW - DAY,
            outcome=COMPLETE,
            videos_due=1,
            videos_summarized=1,
            videos_refused=0,
            requests=1,
            input_tokens=1_000,
            output_tokens=0,
            error=None,
            wait_until=None,
        )

    summary_ = await _run(database, pace)

    assert provider.requests == []
    assert (summary_.outcome, summary_.note) == (
        COMPLETE,
        "the month's budget is spent",
    )
    # Once enough of those tokens are more than 30 days old, it asks again.
    pace.now = NOW + 31 * DAY
    provider.answers = [answered()]
    summary_ = await _run(database, pace)

    assert len(provider.requests) == 1
    assert summary_.outcome is COMPLETE


async def test_the_budget_is_read_again_before_every_video(
    database: Database,
    provider: Provider,
    ceilings: None,
    pace: Pace,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "youtube_summaries_monthly_tokens", 1_000)
    await _videos(database, 1, 2, 3, 4)
    provider.answers = [answered()]

    summary_ = await _run(database, pace)

    # Two answers are 920 tokens; the third passes the budget, and before
    # the fourth the run stops.
    assert len(provider.requests) == 3
    assert (summary_.summarized, summary_.outcome, summary_.note) == (
        3,
        COMPLETE,
        "the month's budget is spent",
    )


# --- the run's minutes ------------------------------------------------------


async def test_a_run_asks_for_no_video_once_its_minutes_are_spent(
    database: Database, provider: Provider, ceilings: None, pace: Pace
) -> None:
    """The video in hand is finished — asked for before the minutes were
    spent and answered after — and the next is not asked for: the run
    records itself complete, saying why."""
    videos = await _videos(database, 1, 2, 3)
    provider.answers = [answered()]
    # The first answer takes the clock to the run's thirty-ninth minute,
    # and the second two minutes more.
    taking = iter((39 * 60, 2 * 60))
    provider.takes = lambda: pace.move(next(taking, 0))

    summary_ = await _run(database, pace)

    assert (summary_.outcome, summary_.requests, summary_.summarized) == (
        COMPLETE,
        2,
        2,
    )
    assert _asked(provider) == videos[:2]
    assert summary_.line().endswith("complete; the run's minutes are spent")
    assert await summary(database, videos[1]) is not None
    # The third was not asked for: neither a summary nor a record.
    assert await summary(database, videos[2]) is None
    assert await record(database, videos[2]) is None
    run = await _the_run(database)
    assert (run.outcome, run.videos_summarized, run.requests, run.error) == (
        COMPLETE,
        2,
        2,
        None,
    )


# --- a 429 -----------------------------------------------------------------


async def test_a_429_on_the_third_video_ends_the_run_rate_limited(
    database: Database, provider: Provider, ceilings: None, pace: Pace
) -> None:
    videos = await _videos(database, 1, 2, 3, 4)
    provider.answers = [answered(), answered(), refused(429, "1302")]

    summary_ = await _run(database, pace)

    assert summary_.outcome is RATE_LIMITED
    assert (summary_.requests, summary_.summarized) == (3, 2)
    assert summary_.wait_until == NOW + 30 * MINUTE
    # The first two keep their summaries, and the third is still due: no
    # failure and no refusal, only the moment it was asked for.
    assert await summary(database, videos[2]) is None
    read = await record(database, videos[2])
    assert read is not None
    assert (read.failures, read.refused_at, read.last_attempt_at) == (
        0,
        None,
        NOW,
    )
    run = await _the_run(database)
    assert (run.outcome, run.wait_until) == (RATE_LIMITED, NOW + 30 * MINUTE)
    assert run.error is not None and videos[2] in run.error
    assert "429" in (run.error or "")
    # Nothing is retried in that run.
    assert len(provider.requests) == 3

    # A later run while the wait lasts makes no request, and is recorded
    # as rate-limited, waiting until the same moment.
    pace.now = NOW + 15 * MINUTE
    again = await _run(database, pace)

    assert len(provider.requests) == 3
    assert (again.outcome, again.wait_until) == (
        RATE_LIMITED,
        NOW + 30 * MINUTE,
    )
    assert len(await runs(database)) == 2

    # After the wait, a run asks.
    pace.now = NOW + 31 * MINUTE
    provider.answers = [answered()]
    later = await _run(database, pace)

    assert _asked(provider)[3:] == videos[2:]
    assert (later.summarized, later.outcome) == (2, COMPLETE)


async def test_a_retry_after_longer_than_the_wait_names_the_moment(
    database: Database, provider: Provider, ceilings: None, pace: Pace
) -> None:
    await _videos(database, 1)
    provider.answers = [refused(429, "1302", **{"Retry-After": "7200"})]

    summary_ = await _run(database, pace)

    assert summary_.wait_until == NOW + 2 * HOUR


async def test_a_retry_after_shorter_than_the_wait_changes_nothing(
    database: Database, provider: Provider, ceilings: None, pace: Pace
) -> None:
    await _videos(database, 1)
    provider.answers = [refused(429, "1302", **{"Retry-After": "60"})]

    summary_ = await _run(database, pace)

    assert summary_.wait_until == NOW + 30 * MINUTE


# --- an overload -----------------------------------------------------------


async def test_an_overload_that_clears_costs_one_pause_and_the_run_reads_on(
    database: Database, provider: Provider, ceilings: None, pace: Pace
) -> None:
    videos = await _videos(database, 1, 2)
    provider.answers = [
        refused(429, "1305"),
        answered("Summary 1."),
        answered("Summary 2."),
    ]

    summary_ = await _run(database, pace)

    assert (summary_.outcome, summary_.summarized) == (COMPLETE, 2)
    assert (summary_.requests, summary_.tokens) == (3, 2 * TOKENS)
    assert _asked(provider) == videos[:1] * 2 + videos[1:]
    # The pause before the asking-again, and the gap before the next video.
    assert pace.slept == [20.0, 1.0]
    first = await summary(database, videos[0])
    assert first is not None and first.text == "Summary 1."


async def test_an_overload_that_stays_leaves_the_video_due_and_the_run_reads_on(
    database: Database, provider: Provider, ceilings: None, pace: Pace
) -> None:
    """The overload is random by the request: a video that outlasts the
    retries is one video's bad luck, and the next is asked for."""
    videos = await _videos(database, 1, 2)
    provider.answers = [refused(429, "1305")] * 10 + [answered("Summary 2.")]

    summary_ = await _run(database, pace)

    assert (summary_.outcome, summary_.requests, summary_.summarized) == (
        COMPLETE,
        11,
        1,
    )
    assert _asked(provider) == videos[:1] * 10 + videos[1:]
    # Nine pauses before the askings-again, then the pause once more and
    # the gap before the next video: no request leaves after a 429 sooner
    # than after a pause.
    assert pace.slept == [20.0] * 10 + [1.0]
    # Still due, as after any 429: no failure and no refusal, and only the
    # moment it was asked for — one video against the day's ceiling,
    # whatever the tries.
    assert await summary(database, videos[0]) is None
    read = await record(database, videos[0])
    assert read is not None
    assert (read.failures, read.refused_at, read.last_attempt_at) == (
        0,
        None,
        NOW,
    )
    async with database.session() as session:
        assert await asked_in_last_day(session, now=NOW) == 2


async def test_a_summary_ends_the_row_of_videos_that_outlasted_the_overload(
    database: Database, provider: Provider, ceilings: None, pace: Pace
) -> None:
    """Two that outlast, a summary, and one that outlasts again: the row
    began again at the last, so the run is not ended."""
    videos = await _videos(database, 1, 2, 3, 4)
    provider.answers = [refused(429, "1305")] * 20 + [
        answered("Summary 3."),
        refused(429, "1305"),
    ]

    summary_ = await _run(database, pace)

    assert (summary_.outcome, summary_.requests, summary_.summarized) == (
        COMPLETE,
        31,
        1,
    )
    assert _asked(provider) == (
        videos[:1] * 10 + videos[1:2] * 10 + videos[2:3] + videos[3:] * 10
    )
    assert pace.slept == (
        [20.0] * 10 + [1.0] + [20.0] * 10 + [1.0, 1.0] + [20.0] * 10
    )
    stored = await summary(database, videos[2])
    assert stored is not None and stored.text == "Summary 3."


async def test_three_overloads_in_a_row_end_the_run_rate_limited_naming_the_three(
    database: Database, provider: Provider, ceilings: None, pace: Pace
) -> None:
    """Three videos in a row that outlast their tries: the provider is
    refusing whatever the video is, and the run waits as after a cap."""
    videos = await _videos(database, 1, 2, 3, 4)
    provider.answers = [refused(429, "1305")]

    summary_ = await _run(database, pace)

    assert (summary_.outcome, summary_.requests, summary_.summarized) == (
        RATE_LIMITED,
        30,
        0,
    )
    assert summary_.wait_until == NOW + 30 * MINUTE
    # The fourth was not reached.
    assert (
        _asked(provider)
        == videos[0:1] * 10 + videos[1:2] * 10 + videos[2:3] * 10
    )
    assert pace.slept == [20.0] * 10 + [1.0] + [20.0] * 10 + [1.0] + [20.0] * 9
    run = await _the_run(database)
    assert (run.outcome, run.wait_until, run.requests) == (
        RATE_LIMITED,
        NOW + 30 * MINUTE,
        30,
    )
    assert run.error is not None
    assert run.error.startswith("3 videos in a row outlasted the overload (")
    assert all(video in run.error for video in videos[:3])
    assert videos[3] not in run.error and "code 1305" in run.error
    # The three stay due, with nothing marked but the moment each was
    # asked for: three against the day's ceiling.
    for video in videos[:3]:
        assert await summary(database, video) is None
        read = await record(database, video)
        assert read is not None
        assert (read.failures, read.refused_at) == (0, None)
    async with database.session() as session:
        assert await asked_in_last_day(session, now=NOW) == 3


async def test_a_retry_after_on_the_last_try_ends_the_run_as_any_named_moment(
    database: Database, provider: Provider, ceilings: None, pace: Pace
) -> None:
    """The provider named a moment, even on the answer that spent the
    retries: it asked to be waited, and nothing is read on past it."""
    videos = await _videos(database, 1, 2)
    provider.answers = [refused(429, "1305")] * 9 + [
        refused(429, "1305", **{"Retry-After": "40"})
    ]

    summary_ = await _run(database, pace)

    assert (summary_.outcome, summary_.requests) == (RATE_LIMITED, 10)
    assert summary_.wait_until == NOW + 30 * MINUTE
    assert _asked(provider) == videos[:1] * 10
    assert pace.slept == [20.0] * 9
    run = await _the_run(database)
    assert run.error is not None and run.error.startswith(videos[0])


# --- a halt ----------------------------------------------------------------


@pytest.mark.parametrize(
    "answer",
    [
        refused(401),
        refused(403),
        refused(429, "1313"),
        refused(429, "1311"),
        refused(429, 1113),
    ],
)
async def test_a_refused_key_or_a_flagged_account_halts_until_resumed(
    database: Database,
    provider: Provider,
    ceilings: None,
    pace: Pace,
    answer: httpx.Response,
) -> None:
    videos = await _videos(database, 1, 2)
    provider.answers = [answer]

    summary_ = await _run(database, pace)

    assert summary_.outcome is HALTED
    assert summary_.error is not None and videos[0] in summary_.error
    assert await summary(database, videos[0]) is None

    # A later run while halted makes no request, and is recorded halted.
    pace.now = NOW + MINUTE
    again = await _run(database, pace)

    assert len(provider.requests) == 1
    assert again.outcome is HALTED
    assert [run.outcome for run in await runs(database)] == [HALTED, HALTED]

    # Resumed: the next run asks.
    async with database.session() as session:
        await resume(session, at=pace.now)
    provider.answers = [answered()]
    pace.now = NOW + 2 * MINUTE
    later = await _run(database, pace)

    assert _asked(provider)[1:] == videos
    assert later.outcome is COMPLETE


async def test_a_message_that_echoes_the_key_reaches_the_run_without_it(
    database: Database, provider: Provider, ceilings: None, pace: Pace
) -> None:
    videos = await _videos(database, 1)
    provider.answers = [
        httpx.Response(
            401,
            json={"error": {"message": f"The key {KEY} is not known here."}},
        )
    ]

    summary_ = await _run(database, pace)

    assert summary_.outcome is HALTED
    run = await _the_run(database)
    assert run.error is not None
    assert KEY not in run.error
    assert "[key]" in run.error
    assert videos[0] in run.error


async def test_without_a_key_nothing_is_asked_and_nothing_is_recorded(
    database: Database,
    provider: Provider,
    pace: Pace,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await _videos(database, 1)
    monkeypatch.setattr(settings, "youtube_summaries_api_key", None)

    with pytest.raises(NoKey, match="youtube_summaries_api_key"):
        await _run(database, pace)

    assert provider.requests == []
    assert await runs(database) == []


# --- a failure -------------------------------------------------------------


async def test_a_timeout_on_the_third_video_fails_the_run_and_leaves_it_due(
    database: Database, provider: Provider, ceilings: None, pace: Pace
) -> None:
    videos = await _videos(database, 1, 2, 3)
    provider.answers = [answered(), answered(), httpx.ReadTimeout("timed out")]

    summary_ = await _run(database, pace)

    assert summary_.outcome is FAILED
    assert summary_.error is not None and videos[2] in summary_.error
    assert await summary(database, videos[0]) is not None
    assert await summary(database, videos[1]) is not None
    assert await summary(database, videos[2]) is None
    read = await record(database, videos[2])
    assert read is not None
    assert (read.failures, read.refused_at) == (1, None)
    assert (await _the_run(database)).outcome is FAILED

    # Still due: the next run asks for it.
    provider.answers = [answered()]
    pace.now = NOW + MINUTE
    later = await _run(database, pace)

    assert _asked(provider)[3:] == [videos[2]]
    assert (later.outcome, read.failures) == (COMPLETE, 1)


async def test_a_5xx_that_clears_is_summarized_with_no_failure_counted(
    database: Database, provider: Provider, ceilings: None, pace: Pace
) -> None:
    videos = await _videos(database, 1, 2)
    provider.answers = [
        refused(500),
        answered("Summary 1."),
        answered("Summary 2."),
    ]

    summary_ = await _run(database, pace)

    assert (summary_.outcome, summary_.summarized) == (COMPLETE, 2)
    assert (summary_.requests, summary_.tokens) == (3, 2 * TOKENS)
    # The pause before the asking-again, and the gap before the next video.
    assert pace.slept == [20.0, 1.0]
    first = await summary(database, videos[0])
    assert first is not None and first.text == "Summary 1."
    read = await record(database, videos[0])
    assert read is not None
    assert (read.failures, read.refused_at) == (0, None)


async def test_a_provider_s_500_fails_the_run_and_the_video_stays_due(
    database: Database, provider: Provider, ceilings: None, pace: Pace
) -> None:
    videos = await _videos(database, 1)
    provider.answers = [refused(500)]

    summary_ = await _run(database, pace)

    assert summary_.outcome is FAILED
    # Asked twice more first, each try one of the run's requests.
    assert (summary_.requests, pace.slept) == (3, [20.0, 20.0])
    read = await record(database, videos[0])
    assert read is not None
    assert (read.failures, read.refused_at) == (1, None)


# --- from the second failure -----------------------------------------------


async def test_from_the_second_failure_on_one_video_it_is_refused_and_the_run_reads_on(
    database: Database, provider: Provider, ceilings: None, pace: Pace
) -> None:
    videos = await _videos(database, 1, 2, 3)

    # The first failure ends the run: asked twice more before it counts.
    provider.answers = [refused(500)]
    first = await _run(database, pace)

    assert first.outcome is FAILED

    # The second: after those that have never failed, the video is
    # refused — once its tries are spent — and the run reads on. The
    # provider answers by the count of requests so far, so the first
    # three here stand for the first run's.
    provider.answers = [
        refused(500),
        refused(500),
        refused(500),
        answered(),
        answered(),
        refused(500),
    ]
    pace.now = NOW + MINUTE
    second = await _run(database, pace)

    assert _asked(provider) == (
        [videos[0]] * 3 + [videos[1], videos[2]] + [videos[0]] * 3
    )
    assert (second.outcome, second.summarized, second.refused) == (
        COMPLETE,
        2,
        1,
    )
    read = await record(database, videos[0])
    assert read is not None
    assert (read.failures, read.refused_at) == (2, NOW + MINUTE)
    assert read.reason is not None and "500" in read.reason

    # Asked for no more while its track and the model stay.
    pace.now = NOW + 2 * MINUTE
    third = await _run(database, pace)

    assert len(provider.requests) == 8
    assert (third.outcome, third.due, third.summarized) == (COMPLETE, 0, 0)


async def test_a_success_clears_the_count(
    database: Database, provider: Provider, ceilings: None, pace: Pace
) -> None:
    videos = await _videos(database, 1)
    provider.answers = [refused(500)]
    await _run(database, pace)
    provider.answers = [answered()]
    pace.now = NOW + MINUTE
    await _run(database, pace)

    # The track changes, and the route fails on the new track: a first
    # failure, and the run ends as failed.
    await reread(database, videos[0], at=LATER, kind=YtSubtitleKind.MANUAL)
    provider.answers = [refused(500)]
    pace.now = NOW + 2 * MINUTE
    third = await _run(database, pace)

    assert third.outcome is FAILED
    read = await record(database, videos[0])
    assert read is not None
    assert (read.failures, read.refused_at) == (1, None)


# --- refusals --------------------------------------------------------------


async def test_a_track_too_long_is_refused_without_a_request(
    database: Database,
    provider: Provider,
    ceilings: None,
    pace: Pace,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "youtube_summaries_max_chars", 50)
    short = await seed(database, 1, minutes=10.0)
    long_ = await seed(
        database,
        2,
        minutes=20.0,
        lines=[{"start": 0, "duration": 1, "text": "x" * 100}],
    )
    provider.answers = [answered()]

    summary_ = await _run(database, pace)

    assert _asked(provider) == [short]
    assert (summary_.outcome, summary_.summarized, summary_.refused) == (
        COMPLETE,
        1,
        1,
    )
    read = await record(database, long_)
    assert read is not None
    assert read.reason is not None
    assert "100 characters" in read.reason and "50" in read.reason
    # Not asked for, so no request for the day's ceiling to count.
    assert read.last_attempt_at is None


async def test_a_request_the_provider_will_not_take_refuses_the_video_with_its_message(
    database: Database, provider: Provider, ceilings: None, pace: Pace
) -> None:
    videos = await _videos(database, 1, 2)
    provider.answers = [refused(400), answered()]

    summary_ = await _run(database, pace)

    assert (summary_.outcome, summary_.summarized, summary_.refused) == (
        COMPLETE,
        1,
        1,
    )
    read = await record(database, videos[0])
    assert read is not None
    assert read.reason is not None
    assert "The provider would not take the request." in read.reason
    assert read.last_attempt_at == NOW


async def test_two_refused_and_then_a_good_one_carries_on(
    database: Database, provider: Provider, ceilings: None, pace: Pace
) -> None:
    await _videos(database, 1, 2, 3)
    provider.answers = [refused(400), refused(400), answered()]

    summary_ = await _run(database, pace)

    assert (summary_.outcome, summary_.refused, summary_.summarized) == (
        COMPLETE,
        2,
        1,
    )


async def test_three_refusals_in_a_row_fail_the_run_naming_the_three(
    database: Database, provider: Provider, ceilings: None, pace: Pace
) -> None:
    videos = await _videos(database, 1, 2, 3, 4)
    provider.answers = [refused(400)]

    summary_ = await _run(database, pace)

    assert summary_.outcome is FAILED
    assert (summary_.refused, summary_.summarized) == (3, 0)
    assert len(provider.requests) == 3
    run = await _the_run(database)
    assert run.error is not None
    assert all(video in run.error for video in videos[:3])
    assert videos[3] not in run.error
    assert [
        video for video in videos if await record(database, video)
    ] == videos[:3]


async def test_a_track_with_nothing_to_say_is_refused_without_a_request(
    database: Database, provider: Provider, ceilings: None, pace: Pace
) -> None:
    silent = await seed(database, 1, minutes=20.0, lines=SILENCE)
    spoken = await seed(database, 2, minutes=10.0)
    provider.answers = [answered()]

    summary_ = await _run(database, pace)

    assert _asked(provider) == [spoken]
    assert (summary_.outcome, summary_.refused, summary_.summarized) == (
        COMPLETE,
        1,
        1,
    )
    read = await record(database, silent)
    assert read is not None
    assert (read.reason, read.last_attempt_at) == (
        "the track has nothing to say",
        None,
    )


# --- the urgent queue --------------------------------------------------------


async def _queue(database: Database, *videos: str, at: datetime = NOW) -> None:
    async with database.session() as session:
        for video in videos:
            await enqueue_urgent(session, video_id=video, at=at)


async def _queued(database: Database) -> list[str]:
    async with database.session() as session:
        rows = await session.scalars(
            select(YtUrgentVideo.video_id).order_by(YtUrgentVideo.queued_at)
        )
    return list(rows)


async def _halt(database: Database) -> None:
    async with database.session() as session:
        await record_run(
            session,
            started_at=NOW - HOUR,
            finished_at=NOW - HOUR,
            outcome=HALTED,
            videos_due=0,
            videos_summarized=0,
            videos_refused=0,
            requests=1,
            input_tokens=0,
            output_tokens=0,
            error="An invented halt.",
            wait_until=None,
        )


async def test_the_pass_summarizes_the_queue_first_and_removes_each_finished(
    database: Database, provider: Provider, ceilings: None, pace: Pace
) -> None:
    """Queued videos go first FIFO — including one past the horizon with
    backfill off — and leave the queue on summary or refusal."""
    due = await _videos(database, 1, 2)
    old = await seed(database, 3, age=60 * DAY, minutes=1.0)
    silent = await seed(database, 4, age=60 * DAY, minutes=1.0, lines=SILENCE)
    await _queue(database, silent, at=NOW - 2 * HOUR)
    await _queue(database, old, at=NOW - HOUR)
    provider.answers = [answered()]

    summary_ = await _run(database, pace)

    assert (
        summary_.outcome,
        summary_.due,
        summary_.summarized,
        summary_.refused,
    ) == (
        COMPLETE,
        4,
        3,
        1,
    )
    assert _asked(provider) == [old, due[0], due[1]]
    assert await _queued(database) == []


async def test_a_rate_limit_or_halt_or_failure_leaves_a_queued_video_queued(
    database: Database, provider: Provider, ceilings: None, pace: Pace
) -> None:
    video = await seed(database, 1, age=60 * DAY)
    await _queue(database, video)

    provider.answers = [refused(429)]
    limited = await _run(database, pace)
    assert limited.outcome is RATE_LIMITED
    assert await _queued(database) == [video]

    provider.answers = [refused(500)]
    pace.now = NOW + 31 * MINUTE
    failed = await _run(database, pace)
    assert failed.outcome is FAILED
    assert await _queued(database) == [video]

    provider.answers = [refused(401)]
    pace.now = NOW + 32 * MINUTE
    halted = await _run(database, pace)
    assert halted.outcome is HALTED
    assert await _queued(database) == [video]


# --- a summary by hand -------------------------------------------------------


async def _fetch(database: Database, pace: Pace, video: str) -> RunSummary:
    return await summarize_video(
        database, video, clock=pace.clock, sleep=pace.sleep
    )


async def test_a_video_is_summarized_by_hand_with_every_ceiling_at_zero(
    database: Database,
    provider: Provider,
    pace: Pace,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "youtube_summaries_daily_videos", 0)
    monkeypatch.setattr(settings, "youtube_summaries_run_videos", 0)
    monkeypatch.setattr(settings, "youtube_summaries_monthly_tokens", 0)
    monkeypatch.setattr(settings, "youtube_summaries_run_minutes", 0)
    monkeypatch.setattr(settings, "youtube_summaries_backfill_enabled", False)
    video = await seed(database, 1, age=60 * DAY)
    await _queue(database, video)
    provider.answers = [answered("By hand.")]

    summary_ = await _fetch(database, pace, video)

    assert (summary_.outcome, summary_.due, summary_.summarized) == (
        COMPLETE,
        1,
        1,
    )
    assert (summary_.requests, summary_.tokens) == (1, TOKENS)
    assert _asked(provider) == [video]
    assert pace.slept == []
    assert await _queued(database) == []
    row = await summary(database, video)
    assert row is not None and row.text == "By hand."
    recorded = await runs(database)
    assert len(recorded) == 1
    assert (
        recorded[0].outcome,
        recorded[0].videos_due,
        recorded[0].videos_summarized,
        recorded[0].input_tokens + recorded[0].output_tokens,
    ) == (COMPLETE, 1, 1, TOKENS)


async def test_a_fetch_without_a_key_or_video_or_track_records_nothing(
    database: Database,
    provider: Provider,
    pace: Pace,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    trackless = await seed_video(database, 1)

    with pytest.raises(YtVideoLookupError, match=f"no video {video_id(9)}"):
        await _fetch(database, pace, video_id(9))
    with pytest.raises(YtVideoLookupError, match="no searchable track"):
        await _fetch(database, pace, trackless)

    monkeypatch.setattr(settings, "youtube_summaries_api_key", None)
    video = await seed(database, 2)
    with pytest.raises(NoKey, match="youtube_summaries_api_key"):
        await _fetch(database, pace, video)

    assert provider.requests == []
    assert await runs(database) == []


async def test_a_fetch_honors_an_open_halt_and_a_429_wait(
    database: Database, provider: Provider, pace: Pace
) -> None:
    video = await seed(database, 1)
    await _queue(database, video)
    await _halt(database)

    halted = await _fetch(database, pace, video)

    assert (halted.outcome, halted.summarized, provider.requests) == (
        HALTED,
        0,
        [],
    )
    assert halted.error is not None and halted.error.startswith("halted since")
    assert await _queued(database) == [video]

    async with database.session() as session:
        await resume(session, at=NOW)
        await record_run(
            session,
            started_at=NOW,
            finished_at=NOW,
            outcome=RATE_LIMITED,
            videos_due=1,
            videos_summarized=0,
            videos_refused=0,
            requests=1,
            input_tokens=0,
            output_tokens=0,
            error="rate-limited",
            wait_until=NOW + 10 * MINUTE,
        )

    waited = await _fetch(database, pace, video)

    assert (waited.outcome, waited.wait_until, provider.requests) == (
        RATE_LIMITED,
        NOW + 10 * MINUTE,
        [],
    )
    assert await _queued(database) == [video]


async def test_a_fetch_that_meets_a_halt_or_429_holds_later_runs(
    database: Database, provider: Provider, ceilings: None, pace: Pace
) -> None:
    video = await seed(database, 1)
    await _queue(database, video)

    provider.answers = [refused(429)]
    limited = await _fetch(database, pace, video)
    assert limited.outcome is RATE_LIMITED
    assert await _queued(database) == [video]
    assert (await _run(database, pace)).outcome is RATE_LIMITED
    assert len(provider.requests) == 1

    pace.now = NOW + 31 * MINUTE
    provider.answers = [refused(401)]
    halted = await _fetch(database, pace, video)
    assert halted.outcome is HALTED
    assert await _queued(database) == [video]
    assert (await _run(database, pace)).outcome is HALTED
    assert len(provider.requests) == 2


async def test_a_fetch_already_settled_asks_nothing_and_clears_the_queue(
    database: Database, provider: Provider, pace: Pace
) -> None:
    done = await seed(database, 1)
    await written(database, done)
    await _queue(database, done)

    first = await _fetch(database, pace, done)

    assert (first.outcome, first.due, first.summarized, provider.requests) == (
        COMPLETE,
        0,
        0,
        [],
    )
    assert first.note is not None and "already summarized" in first.note
    assert await _queued(database) == []

    # A new reading of the track asks again.
    await reread(database, done, at=LATER, kind=YtSubtitleKind.MANUAL)
    provider.answers = [answered("After upgrade.")]
    again = await _fetch(database, pace, done)
    assert (again.outcome, again.summarized) == (COMPLETE, 1)
    row = await summary(database, done)
    assert row is not None and row.text == "After upgrade."


async def test_a_fetch_refusal_clears_the_queue_and_settled_refusal_stops(
    database: Database, provider: Provider, pace: Pace
) -> None:
    video = await seed(database, 1, lines=SILENCE)
    await _queue(database, video)

    refused_now = await _fetch(database, pace, video)

    assert (refused_now.outcome, refused_now.refused, provider.requests) == (
        COMPLETE,
        1,
        [],
    )
    assert await _queued(database) == []

    again = await _fetch(database, pace, video)
    assert (again.due, again.refused, provider.requests) == (0, 0, [])
    assert again.note is not None and "refused already" in again.note
