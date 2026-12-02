"""The subtitles pass, on real rows of a `_test` database and a fake engine.

The engine is never run: a fake stands where ``build_engine`` puts the
real one, answering for each video what the test says, and the track
comes from a mock transport over a fixture written for the tests. Every
scenario of the pass is answered on rows: what a run reads, what stops
it, and how each stop is recorded.
"""

from datetime import datetime, timedelta
from typing import Any

import httpx
import pytest
from conftest import FIXTURES
from sqlalchemy import func, select
from subtitles_seed import NOW, reading, runs, seed_channel, seed_video, track
from yt_dlp.extractor.common import ExtractorError
from yt_dlp.networking.exceptions import TransportError
from yt_dlp.utils import DownloadError
from ytfakes import video_id

from itgraph.config import ProxyType, settings
from itgraph.db.models import (
    YtLang,
    YtQuotaDay,
    YtRequest,
    YtSubtitleKind,
    YtSubtitleReading,
    YtSubtitleRunOutcome,
)
from itgraph.db.session import Database
from itgraph.db.yt_subtitles import (
    asked_in_last_day,
    due_videos,
    record_run,
    resume,
)
from itgraph.yt import subtitles
from itgraph.yt.subtitles import BOT_CHECK, NoRoute
from itgraph.yt.subtitles_pass import SubtitlesSummary, run_subtitles

HOUR = timedelta(hours=1)
DAY = timedelta(days=1)
# What production answered the engine's address with, on 2026-11-29.
BODY = (FIXTURES / "subtitles_track_transcript.xml").read_bytes()
AGENT = {"User-Agent": "invented-agent/1.0"}


class FakeEngine:
    """Stands where ``build_engine`` puts the real one.

    ``answers`` maps a video id to what the engine does for it: a
    result, or an error to raise. A video not in it has no track.
    """

    def __init__(self) -> None:
        self.answers: dict[str, Any] = {}
        self.asked: list[str] = []
        self.closed = False
        self.track_status = 200

    def extract_info(
        self, url: str, *, download: bool, process: bool
    ) -> dict[str, Any]:
        assert download is False and process is True
        video = url.rsplit("v=", 1)[1]
        self.asked.append(video)
        answer = self.answers.get(video, {"http_headers": AGENT})
        if isinstance(answer, BaseException):
            raise answer
        return answer

    def close(self) -> None:
        self.closed = True


def _address(video: str, language: str, **query: str) -> dict[str, str]:
    tail = "".join(f"&{key}={value}" for key, value in query.items())
    return {
        "ext": "json3",
        "url": (
            f"https://www.youtube.com/api/timedtext?v={video}"
            f"&lang={language}&fmt=json3{tail}"
        ),
    }


def generated(video: str, language: str = "en") -> dict[str, Any]:
    """A generated track as the engine lists it: the same address twice,
    under the language with ``-orig`` and under the language.
    """
    return {
        "http_headers": AGENT,
        "automatic_captions": {
            f"{language}-orig": [_address(video, language, kind="asr")],
            language: [_address(video, language, kind="asr")],
        },
    }


def by_hand(video: str, language: str = "en") -> dict[str, Any]:
    return {
        "http_headers": AGENT,
        "subtitles": {language: [_address(video, language)]},
    }


def _wrapped(cause: BaseException, message: str) -> DownloadError:
    return DownloadError(message, (type(cause), cause, None))


def refusal(video: str, reason: str = "Private video") -> DownloadError:
    return _wrapped(
        ExtractorError(f"{video}: {reason}", expected=True),
        f"ERROR: [youtube] {video}: {reason}",
    )


def bot_check(video: str) -> DownloadError:
    return _wrapped(
        ExtractorError(f"{video}: {BOT_CHECK}", expected=True),
        f"ERROR: [youtube] {video}: {BOT_CHECK}",
    )


def route_down() -> DownloadError:
    return _wrapped(
        TransportError("Cannot connect to proxy"), "unable to download webpage"
    )


class Pace:
    """A clock that stands still until moved, and a sleep that only counts."""

    def __init__(self) -> None:
        self.now = NOW
        self.slept: list[float] = []

    def clock(self) -> datetime:
        return self.now

    async def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)


@pytest.fixture
def pace() -> Pace:
    return Pace()


@pytest.fixture
def pace_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    """A ceiling to read under, the backfill off, and a route configured."""
    for name, value in (
        ("youtube_subtitles_daily_videos", 1_000),
        ("youtube_subtitles_run_videos", 150),
        ("youtube_subtitles_backfill_enabled", False),
        ("youtube_subtitles_gap_seconds", 3.0),
        ("youtube_subtitles_monthly_gigabytes", 250),
        ("youtube_watch_horizon_days", 29.0),
        ("proxy_type", ProxyType.SOCKS5),
        ("proxy_host", "proxy.invalid"),
        ("proxy_port", 1080),
    ):
        monkeypatch.setattr(settings, name, value)


@pytest.fixture
def engine(pace_settings: None, monkeypatch: pytest.MonkeyPatch) -> FakeEngine:
    fake = FakeEngine()
    monkeypatch.setattr(subtitles, "build_engine", lambda logger, spent: fake)

    def track_client(proxy: str) -> httpx.AsyncClient:
        def answer(request: httpx.Request) -> httpx.Response:
            return httpx.Response(fake.track_status, content=BODY)

        return httpx.AsyncClient(transport=httpx.MockTransport(answer))

    monkeypatch.setattr(subtitles, "track_client", track_client)
    return fake


async def _seed_videos(
    database: Database, *numbers: int, published: datetime = NOW - 10 * DAY
) -> list[str]:
    """Videos of the seed channel, the lowest number the longest.

    So that the due order is the order of the numbers, whatever else.
    """
    for number in numbers:
        await seed_video(
            database,
            number,
            published=published,
            minutes=10.0 + len(numbers) - number,
        )
    return [video_id(number) for number in numbers]


async def _videos(
    database: Database, *numbers: int, published: datetime = NOW - 10 * DAY
) -> list[str]:
    await seed_channel(database)
    return await _seed_videos(database, *numbers, published=published)


async def _of_channels(database: Database, *channels: int) -> list[str]:
    """Video ``n`` of the channel ``channels[n - 1]``, in the order given:
    the first the longest, so that it is the order they are read in."""
    for channel in dict.fromkeys(channels):
        await seed_channel(database, number=channel)
    for number, channel in enumerate(channels, start=1):
        await seed_video(
            database,
            number,
            published=NOW - 10 * DAY,
            minutes=10.0 + len(channels) - number,
            channel=channel,
        )
    return [video_id(number) for number in range(1, len(channels) + 1)]


def dubbed(video: str, *languages: str) -> dict[str, Any]:
    """A generated track in each language, listed as a dubbed video lists
    them, and nothing that says which is the video's own."""
    return {
        "http_headers": AGENT,
        "automatic_captions": {
            key: [_address(video, language, kind="asr")]
            for language in languages
            for key in (f"{language}-orig", language)
        },
    }


def original_audio(language: str) -> dict[str, Any]:
    """Formats as the engine names them on a video with several audio
    tracks: the original audio's carries the highest language preference."""
    return {"formats": [{"language": language, "language_preference": 10}]}


async def _run(
    database: Database, pace: Pace, **options: Any
) -> SubtitlesSummary:
    return await run_subtitles(
        database, clock=pace.clock, sleep=pace.sleep, **options
    )


async def _outcome(database: Database, video: str) -> YtSubtitleReading | None:
    row = await reading(database, video)
    assert row is not None
    return row.first_outcome


async def _due(database: Database) -> list[str]:
    async with database.session() as session:
        _, due = await due_videos(session, now=NOW, limit=100)
    return [video.video_id for video in due]


# --- what a run reads --------------------------------------------------------


async def test_a_run_reads_what_is_due_one_video_at_a_time(
    database: Database, engine: FakeEngine, pace: Pace
) -> None:
    videos = await _videos(database, 1, 2, 3)
    for video in videos:
        engine.answers[video] = generated(video)

    summary = await _run(database, pace)

    assert summary.outcome is YtSubtitleRunOutcome.COMPLETE
    assert (summary.due, summary.read, summary.found) == (3, 3, 3)
    assert engine.asked == videos
    # Before each track, and before each video after the first: the gap
    # separates every request from the one before it.
    assert pace.slept == [3.0] * 5
    assert summary.requests == 3
    assert summary.bytes == 3 * len(BODY)
    assert engine.closed is True
    for video in videos:
        assert await _outcome(database, video) is YtSubtitleReading.FOUND
        stored = await track(database, video)
        assert stored is not None and len(stored.lines) == 3
        # The video's language, without the engine's `-orig`.
        assert stored.language == "en"

    recorded = await runs(database)
    assert len(recorded) == 1
    run = recorded[0]
    assert run.outcome is YtSubtitleRunOutcome.COMPLETE
    assert (run.videos_due, run.videos_read, run.found) == (3, 3, 3)
    assert (run.requests, run.bytes) == (3, 3 * len(BODY))


async def test_a_video_without_a_track_is_recorded_as_none(
    database: Database, engine: FakeEngine, pace: Pace
) -> None:
    video = (await _videos(database, 1))[0]

    summary = await _run(database, pace)

    assert summary.none == 1
    assert await _outcome(database, video) is YtSubtitleReading.NONE
    assert await track(database, video) is None


async def test_a_dubbed_video_keeps_the_track_of_its_original_audio(
    database: Database, engine: FakeEngine, pace: Pace
) -> None:
    """What production got wrong from 2026-11-29 to 2026-12-02: of a
    video dubbed into Arabic and English it kept the Arabic."""
    video = (await _videos(database, 1))[0]
    engine.answers[video] = {
        **dubbed(video, "ar", "en"),
        **original_audio("en-US"),
    }

    assert (await _run(database, pace)).found == 1

    stored = await track(database, video)
    assert stored is not None and stored.language == "en"


async def test_a_former_stream_s_chat_replay_is_not_asked_for(
    database: Database, engine: FakeEngine, pace: Pace
) -> None:
    """A stream that has ended and has no captions: the engine lists its
    chat replay, the page's own address. It ended runs in production from
    2026-11-29 to 2026-12-02, each downloading that page."""
    video = (await _videos(database, 1))[0]
    engine.answers[video] = {
        "http_headers": AGENT,
        "subtitles": {
            "live_chat": [
                {
                    "url": "https://www.youtube.com/watch?v="
                    f"{video}&bpctr=9999999999&has_verified=1",
                    "ext": "json",
                }
            ]
        },
    }

    summary = await _run(database, pace)

    assert (summary.outcome, summary.none, summary.bytes) == (
        YtSubtitleRunOutcome.COMPLETE,
        1,
        0,
    )
    assert await _outcome(database, video) is YtSubtitleReading.NONE


async def test_no_unit_is_booked(
    database: Database, engine: FakeEngine, pace: Pace
) -> None:
    video = (await _videos(database, 1))[0]
    engine.answers[video] = generated(video)

    await _run(database, pace)

    async with database.session() as session:
        assert (
            await session.scalar(select(func.count()).select_from(YtQuotaDay))
            == 0
        )
        assert (
            await session.scalar(select(func.count()).select_from(YtRequest))
            == 0
        )


async def test_a_track_by_hand_wins_over_a_generated_one_in_one_language(
    database: Database, engine: FakeEngine, pace: Pace
) -> None:
    video = (await _videos(database, 1))[0]
    engine.answers[video] = {**generated(video), **by_hand(video)}

    assert (await _run(database, pace)).found == 1

    stored = await track(database, video)
    assert stored is not None
    assert (stored.language, stored.kind) == ("en", YtSubtitleKind.MANUAL)


async def test_a_track_by_hand_at_the_second_reading_replaces_a_generated_one(
    database: Database, engine: FakeEngine, pace: Pace
) -> None:
    video = (await _videos(database, 1, published=NOW - 5 * DAY))[0]
    engine.answers[video] = generated(video)
    assert (await _run(database, pace)).found == 1

    pace.now = NOW + 23.5 * DAY
    engine.answers[video] = by_hand(video)
    second = await _run(database, pace)

    assert second.read == 1
    stored = await track(database, video)
    assert stored is not None
    assert stored.kind is YtSubtitleKind.MANUAL
    assert stored.fetched_at == pace.now
    row = await reading(database, video)
    assert row is not None and row.second_outcome is YtSubtitleReading.FOUND
    # And never again.
    pace.now = NOW + 27 * DAY
    engine.asked.clear()
    assert (await _run(database, pace)).read == 0
    assert engine.asked == []


async def test_the_same_track_again_leaves_the_stored_one_as_it_was(
    database: Database, engine: FakeEngine, pace: Pace
) -> None:
    video = (await _videos(database, 1, published=NOW - 5 * DAY))[0]
    engine.answers[video] = generated(video)
    await _run(database, pace)

    pace.now = NOW + 23.5 * DAY
    await _run(database, pace)

    stored = await track(database, video)
    assert stored is not None and stored.fetched_at == NOW


# --- the ceilings and the budget ---------------------------------------------


async def test_the_default_ceiling_reads_nothing(
    database: Database,
    engine: FakeEngine,
    pace: Pace,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await _videos(database, 1, 2)
    monkeypatch.setattr(settings, "youtube_subtitles_daily_videos", 0)

    summary = await _run(database, pace)

    assert summary.outcome is YtSubtitleRunOutcome.COMPLETE
    assert (summary.due, summary.read) == (2, 0)
    assert engine.asked == [] and pace.slept == []
    assert (await runs(database))[0].videos_read == 0


async def test_the_day_s_ceiling_is_spent_until_its_readings_age(
    database: Database,
    engine: FakeEngine,
    pace: Pace,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    videos = await _videos(database, 1, 2)
    for video in videos:
        engine.answers[video] = generated(video)
    monkeypatch.setattr(settings, "youtube_subtitles_daily_videos", 1)

    assert (await _run(database, pace)).read == 1

    second = await _run(database, pace)
    assert (second.read, second.outcome) == (0, YtSubtitleRunOutcome.COMPLETE)
    assert second.note == "the day's ceiling is spent"

    pace.now = NOW + 25 * HOUR
    engine.asked.clear()
    assert (await _run(database, pace)).read == 1
    assert engine.asked == [videos[1]]


async def test_a_run_reads_what_the_day_has_left(
    database: Database,
    engine: FakeEngine,
    pace: Pace,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """What production got wrong from 2026-11-29: the day's count already
    held a run's own reads, so the run stopped at half of the remainder
    and called the ceiling spent."""
    first = (await _videos(database, 1))[0]
    engine.answers[first] = generated(first)
    assert (await _run(database, pace)).read == 1
    more = await _seed_videos(database, *range(2, 12))
    for video in more:
        engine.answers[video] = generated(video)
    monkeypatch.setattr(settings, "youtube_subtitles_daily_videos", 5)

    summary = await _run(database, pace)

    assert (summary.read, summary.note) == (4, None)
    assert engine.asked[-4:] == more[:4]
    again = await _run(database, pace)
    assert (again.read, again.note) == (0, "the day's ceiling is spent")


async def test_a_run_s_own_bound(
    database: Database,
    engine: FakeEngine,
    pace: Pace,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    videos = await _videos(database, 1, 2, 3, 4, 5)
    monkeypatch.setattr(settings, "youtube_subtitles_run_videos", 2)

    assert (await _run(database, pace)).read == 2
    assert (await _run(database, pace)).read == 2
    assert (await _run(database, pace)).read == 1
    assert engine.asked == videos


async def test_the_month_s_budget_is_spent_until_its_runs_age(
    database: Database,
    engine: FakeEngine,
    pace: Pace,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    video = (await _videos(database, 1))[0]
    engine.answers[video] = generated(video)
    async with database.session() as session:
        await record_run(
            session,
            started_at=NOW - DAY,
            finished_at=NOW - DAY,
            outcome=YtSubtitleRunOutcome.COMPLETE,
            videos_due=0,
            videos_read=0,
            found=0,
            none=0,
            unreadable=0,
            requests=4,
            bytes=250 * 1024**3,
            error=None,
        )

    stopped = await _run(database, pace)
    assert (stopped.read, stopped.note) == (0, "the month's budget is spent")
    assert engine.asked == []

    # A day past the window the same video, now past the loop's horizon,
    # is read with the backfill on.
    pace.now = NOW + 31 * DAY
    monkeypatch.setattr(settings, "youtube_subtitles_backfill_enabled", True)
    again = await _run(database, pace)
    assert (again.read, again.note) == (1, None)


# --- the bot check -----------------------------------------------------------


async def test_the_third_video_s_bot_check_halts_collection(
    database: Database, engine: FakeEngine, pace: Pace
) -> None:
    videos = await _videos(database, 1, 2, 3, 4)
    for video in videos[:2]:
        engine.answers[video] = generated(video)
    engine.answers[videos[2]] = bot_check(videos[2])

    summary = await _run(database, pace)

    assert summary.outcome is YtSubtitleRunOutcome.HALTED
    assert summary.read == 2
    assert engine.asked == videos[:3]
    # The first two keep what they got, the third is still due, and the
    # fourth was never asked for.
    assert await _outcome(database, videos[0]) is YtSubtitleReading.FOUND
    assert await _outcome(database, videos[1]) is YtSubtitleReading.FOUND
    assert await reading(database, videos[2]) is None
    recorded = await runs(database)
    assert recorded[0].outcome is YtSubtitleRunOutcome.HALTED
    assert recorded[0].error == BOT_CHECK

    # While it is not resumed, no run asks for anything.
    engine.asked.clear()
    pace.slept.clear()
    later = await _run(database, pace)
    assert (later.outcome, engine.asked, pace.slept) == (
        YtSubtitleRunOutcome.HALTED,
        [],
        [],
    )
    assert (await runs(database))[1].outcome is YtSubtitleRunOutcome.HALTED

    # Resumed: both halted rows, the one that stopped and the one that
    # only recorded itself stopped. The next run reads.
    async with database.session() as session:
        assert await resume(session, at=pace.now) == 2
    engine.answers[videos[2]] = generated(videos[2])
    pace.slept.clear()
    resumed = await _run(database, pace)
    assert resumed.outcome is YtSubtitleRunOutcome.COMPLETE
    assert resumed.read == 2 and engine.asked == videos[2:]


@pytest.mark.parametrize("status", [403, 429])
async def test_a_track_refused_is_a_bot_check(
    database: Database, engine: FakeEngine, pace: Pace, status: int
) -> None:
    video = (await _videos(database, 1))[0]
    engine.answers[video] = generated(video)
    engine.track_status = status

    summary = await _run(database, pace)

    assert summary.outcome is YtSubtitleRunOutcome.HALTED
    assert await reading(database, video) is None


# --- failures and refusals ---------------------------------------------------


async def test_a_failure_ends_the_run_and_marks_nothing(
    database: Database, engine: FakeEngine, pace: Pace
) -> None:
    videos = await _videos(database, 1, 2)
    engine.answers[videos[0]] = route_down()

    first = await _run(database, pace)
    # The run ends at the failure: the second video is not asked for.
    assert first.outcome is YtSubtitleRunOutcome.FAILED
    assert engine.asked == videos[:1]

    # The one that failed now goes after the one that never has.
    second = await _run(database, pace)
    assert second.outcome is YtSubtitleRunOutcome.FAILED
    assert engine.asked[-2:] == [videos[1], videos[0]]
    assert await _outcome(database, videos[1]) is YtSubtitleReading.NONE

    for _ in range(10):
        assert (
            await _run(database, pace)
        ).outcome is YtSubtitleRunOutcome.FAILED

    row = await reading(database, videos[0])
    assert row is not None
    # One failure in each of the twelve runs so far, and nothing marked.
    assert (row.failures, row.first_read_at) == (12, None)
    assert (await _due(database))[0] == videos[0]

    engine.answers[videos[0]] = generated(videos[0])
    mended = await _run(database, pace)
    assert mended.outcome is YtSubtitleRunOutcome.COMPLETE
    assert engine.asked[-1:] == [videos[0]]
    assert await _outcome(database, videos[0]) is YtSubtitleReading.FOUND


async def test_a_refusal_is_recorded_with_its_reason_and_never_asked_again(
    database: Database, engine: FakeEngine, pace: Pace
) -> None:
    video = (await _videos(database, 1, published=NOW - 5 * DAY))[0]
    engine.answers[video] = refusal(video, "Private video")

    summary = await _run(database, pace)
    assert summary.unreadable == 1
    row = await reading(database, video)
    assert row is not None
    assert row.first_outcome is YtSubtitleReading.UNREADABLE
    assert row.reason == "Private video"

    pace.now = NOW + 23.5 * DAY
    engine.asked.clear()
    assert (await _run(database, pace)).read == 0
    assert engine.asked == []


async def test_three_channels_refused_in_a_row_halt_collection_until_resumed(
    database: Database, engine: FakeEngine, pace: Pace
) -> None:
    members_only = "Join this channel to get access to members-only content"
    videos = await _of_channels(database, 1, 2, 3, 1)
    for video in videos[:3]:
        engine.answers[video] = refusal(video, members_only)
    engine.answers[videos[3]] = generated(videos[3])

    summary = await _run(database, pace)

    assert summary.outcome is YtSubtitleRunOutcome.HALTED
    # The run names the three, for a person to read; each keeps YouTube's
    # reason, so that a resumed run moves past it.
    assert summary.error is not None
    assert all(video in summary.error for video in videos[:3])
    assert engine.asked == videos[:3]
    for video in videos[:3]:
        row = await reading(database, video)
        assert row is not None
        assert row.first_outcome is YtSubtitleReading.UNREADABLE
        assert row.reason == members_only

    # No later run makes a request until a person resumes it.
    engine.asked.clear()
    later = await _run(database, pace)
    assert (later.outcome, later.read, engine.asked) == (
        YtSubtitleRunOutcome.HALTED,
        0,
        [],
    )

    # Resumed: both halted rows, as after a bot check.
    async with database.session() as session:
        assert await resume(session, at=pace.now) == 2
        await session.commit()
    engine.asked.clear()
    resumed = await _run(database, pace)

    assert (resumed.outcome, resumed.found, engine.asked) == (
        YtSubtitleRunOutcome.COMPLETE,
        1,
        [videos[3]],
    )


async def test_three_refused_of_one_channel_end_nothing(
    database: Database, engine: FakeEngine, pace: Pace
) -> None:
    """A channel's members-only videos come in a row; YouTube refusing
    them says nothing of the route."""
    videos = await _of_channels(database, 1, 1, 1, 1)
    for video in videos[:3]:
        engine.answers[video] = refusal(video)
    engine.answers[videos[3]] = generated(videos[3])

    summary = await _run(database, pace)

    assert (
        summary.outcome,
        summary.unreadable,
        summary.found,
        engine.asked,
    ) == (YtSubtitleRunOutcome.COMPLETE, 3, 1, videos)


async def test_two_channels_then_the_first_again_carries_on(
    database: Database, engine: FakeEngine, pace: Pace
) -> None:
    """Three in a row, but of two channels: not a route that has changed."""
    videos = await _of_channels(database, 1, 2, 1, 1)
    for video in videos[:3]:
        engine.answers[video] = refusal(video)
    engine.answers[videos[3]] = generated(videos[3])

    summary = await _run(database, pace)

    assert (
        summary.outcome,
        summary.unreadable,
        summary.found,
        engine.asked,
    ) == (YtSubtitleRunOutcome.COMPLETE, 3, 1, videos)


async def test_two_refusals_then_a_good_one(
    database: Database, engine: FakeEngine, pace: Pace
) -> None:
    videos = await _of_channels(database, 1, 2, 1)
    for video in videos[:2]:
        engine.answers[video] = refusal(video)
    engine.answers[videos[2]] = generated(videos[2])

    summary = await _run(database, pace)

    assert summary.outcome is YtSubtitleRunOutcome.COMPLETE
    assert (summary.unreadable, summary.found) == (2, 1)
    for video in videos[:2]:
        assert await _outcome(database, video) is YtSubtitleReading.UNREADABLE


async def test_where_nothing_names_the_video_s_own_the_channel_s_language_decides(
    database: Database, engine: FakeEngine, pace: Pace
) -> None:
    video = (await _videos(database, 1))[0]
    engine.answers[video] = dubbed(video, "ar", "bn", "en")

    summary = await _run(database, pace)

    assert (summary.outcome, summary.found) == (
        YtSubtitleRunOutcome.COMPLETE,
        1,
    )
    stored = await track(database, video)
    assert stored is not None and stored.language == "en"


async def test_a_channel_in_another_language_fails_the_run_naming_the_languages(
    database: Database, engine: FakeEngine, pace: Pace
) -> None:
    await seed_channel(database, number=2, lang=YtLang.OTHER)
    video = await seed_video(database, 1, published=NOW - 10 * DAY, channel=2)
    engine.answers[video] = dubbed(video, "ar", "de")

    summary = await _run(database, pace)

    assert summary.outcome is YtSubtitleRunOutcome.FAILED
    assert summary.error is not None
    assert "ar, de" in summary.error and "other" in summary.error
    row = await reading(database, video)
    assert row is not None
    # A failure like any other: counted, and nothing marked.
    assert (row.failures, row.first_read_at) == (1, None)
    assert await _due(database) == [video]


# --- the record --------------------------------------------------------------


async def test_a_run_that_dies_leaves_no_record(
    database: Database,
    engine: FakeEngine,
    pace: Pace,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Killed by what it could not answer: an error of the pass's own,
    not an answer from YouTube, which would end the run as failed."""
    from itgraph.yt import subtitles_pass

    await _videos(database, 1)

    def die(*args: Any, **kwargs: Any) -> Any:
        raise RuntimeError("an invented bug")

    monkeypatch.setattr(subtitles_pass, "due_videos", die)

    with pytest.raises(RuntimeError):
        await _run(database, pace)

    assert await runs(database) == []
    assert engine.closed is True


async def test_a_run_by_hand_is_bounded_by_its_limit_whatever_the_ceiling(
    database: Database,
    engine: FakeEngine,
    pace: Pace,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    videos = await _videos(database, 1, 2, 3, 4, 5)
    for video in videos:
        engine.answers[video] = generated(video)
    monkeypatch.setattr(settings, "youtube_subtitles_daily_videos", 0)

    summary = await _run(database, pace, limit=3)

    assert (summary.due, summary.read) == (5, 3)
    assert engine.asked == videos[:3]
    async with database.session() as session:
        assert await asked_in_last_day(session, now=NOW) == 3
    recorded = await runs(database)
    assert recorded[0].videos_read == 3


async def test_with_no_route_nothing_is_asked_and_nothing_recorded(
    database: Database,
    monkeypatch: pytest.MonkeyPatch,
    pace: Pace,
    pace_settings: None,
) -> None:
    """The real ``build_engine``: no proxy configured means no request."""
    await _videos(database, 1)
    monkeypatch.setattr(settings, "proxy_host", None)

    with pytest.raises(NoRoute):
        await _run(database, pace)

    assert await runs(database) == []
