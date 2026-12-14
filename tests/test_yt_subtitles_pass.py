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
from yt_dlp.extractor.common import ExtractorError
from yt_dlp.networking.exceptions import TransportError
from yt_dlp.utils import DownloadError
from yt_subtitles_seed import (
    NOW,
    reading,
    runs,
    seed_channel,
    seed_video,
    stored_track,
    track,
)
from ytfakes import video_id

from itgraph.config import ProxyType, settings
from itgraph.db.models import (
    YtLang,
    YtQuotaDay,
    YtRequest,
    YtSubtitleKind,
    YtSubtitleLang,
    YtSubtitleReading,
    YtSubtitleRunOutcome,
    YtUrgentVideo,
)
from itgraph.db.session import Database
from itgraph.db.yt_subtitles import (
    asked_in_last_day,
    due_videos,
    enqueue_urgent,
    record_run,
    resume,
)
from itgraph.db.yt_videos import YtVideoLookupError
from itgraph.yt import subtitles
from itgraph.yt.subtitles import BOT_CHECK, NoRoute
from itgraph.yt.subtitles_pass import (
    SubtitlesSummary,
    fetch_video_subtitles,
    run_subtitles,
)

EN = YtSubtitleLang.EN
RU = YtSubtitleLang.RU
MANUAL = YtSubtitleKind.MANUAL
ASR = YtSubtitleKind.ASR
DUB = YtSubtitleKind.DUB

HOUR = timedelta(hours=1)
DAY = timedelta(days=1)
# What production answered the engine's address with, on 2026-11-29.
BODY = (FIXTURES / "subtitles_track_transcript.xml").read_bytes()
AGENT = {"User-Agent": "invented-agent/1.0"}


class FakeEngine:
    """Stands where ``build_engine`` puts the real one.

    ``answers`` maps a video id to what the engine does for it: a
    result, or an error to raise. A video not in it has no track. A
    listing costs what the real one's does — the page and a player
    answer, two requests of the run's — and ``asked_tracks`` holds the
    addresses the pass asked for a track, in order, each answered with
    the fixture's body.
    """

    def __init__(self) -> None:
        self.answers: dict[str, Any] = {}
        self.asked: list[str] = []
        self.asked_tracks: list[str] = []
        self.spent = subtitles.Spent()
        self.closed = False
        self.track_status = 200
        self.track_body = BODY

    def extract_info(
        self, url: str, *, download: bool, process: bool
    ) -> dict[str, Any]:
        assert download is False and process is True
        video = url.rsplit("v=", 1)[1]
        self.asked.append(video)
        self.spent.requests += 2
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

    def build(logger: Any, spent: subtitles.Spent) -> FakeEngine:
        # The real engine's requests are the run's; the fake's are too.
        fake.spent = spent
        return fake

    monkeypatch.setattr(subtitles, "build_engine", build)

    def answer(request: httpx.Request) -> httpx.Response:
        fake.asked_tracks.append(str(request.url))
        return httpx.Response(fake.track_status, content=fake.track_body)

    monkeypatch.setattr(
        subtitles,
        "track_client",
        lambda proxy: httpx.AsyncClient(transport=httpx.MockTransport(answer)),
    )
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
    # A video: the page and the player answer that name its tracks, and the track.
    assert summary.requests == 9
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
    assert (run.requests, run.bytes) == (9, 3 * len(BODY))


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


# --- an English track for every video, the Russian original beside it --------


async def _russian_video(
    database: Database,
    number: int = 1,
    published: datetime = NOW - 10 * DAY,
) -> str:
    """A video of the Russian seed channel, speaking Russian."""
    await seed_channel(database, lang=YtLang.RU)
    return await seed_video(
        database, number, published=published, minutes=12.5
    )


async def _both(database: Database, video: str) -> tuple[Any, Any]:
    return (
        await track(database, video),
        await track(database, video, lang=RU),
    )


async def test_a_russian_video_dubbed_into_english_keeps_the_dub_s_captions(
    database: Database, engine: FakeEngine, pace: Pace
) -> None:
    video = await _russian_video(database)
    engine.answers[video] = {
        **dubbed(video, "en", "ru"),
        **original_audio("ru"),
    }

    summary = await _run(database, pace)

    assert (summary.found, summary.requests) == (1, 4)
    english, russian = await _both(database, video)
    assert (english.lang, english.language, english.kind) == (EN, "en", DUB)
    assert (russian.lang, russian.language, russian.kind) == (RU, "ru", ASR)
    # The English track is asked for first, each after the gap.
    assert [url.split("lang=")[1][:2] for url in engine.asked_tracks] == [
        "en",
        "ru",
    ]
    assert pace.slept == [3.0, 3.0]


async def test_a_russian_video_with_no_dub_keeps_its_russian_track_alone(
    database: Database, engine: FakeEngine, pace: Pace
) -> None:
    """The track is not translated: YouTube answers a translation with a
    429, to every caller without cookies."""
    video = await _russian_video(database)
    engine.answers[video] = {**generated(video, "ru"), **original_audio("ru")}

    summary = await _run(database, pace)

    assert (summary.found, summary.requests) == (1, 3)
    english, russian = await _both(database, video)
    assert english is None
    assert (russian.lang, russian.language, russian.kind) == (RU, "ru", ASR)
    # The Russian track's own address, and no address with a translation.
    assert len(engine.asked_tracks) == 1
    assert all("tlang=" not in url for url in engine.asked_tracks)


async def test_a_video_in_another_language_keeps_nothing(
    database: Database, engine: FakeEngine, pace: Pace
) -> None:
    """A video of a channel in another language, with a track by hand and
    nothing YouTube dubbed into English: the track is neither kept nor
    translated."""
    video = (await _videos(database, 1))[0]
    engine.answers[video] = {**by_hand(video, "iw"), **original_audio("iw")}

    summary = await _run(database, pace)

    assert (summary.none, summary.requests) == (1, 2)
    english, russian = await _both(database, video)
    assert english is None and russian is None
    assert engine.asked_tracks == []
    assert await _outcome(database, video) is YtSubtitleReading.NONE


async def test_an_english_video_on_a_russian_channel_keeps_no_russian_track(
    database: Database, engine: FakeEngine, pace: Pace
) -> None:
    """A Russian dub of a video that speaks English is not an original,
    and is kept by no rule."""
    video = await _russian_video(database)
    engine.answers[video] = {
        **dubbed(video, "en", "ru"),
        **original_audio("en"),
    }

    summary = await _run(database, pace)

    assert (summary.found, summary.requests) == (1, 3)
    english, russian = await _both(database, video)
    assert english is not None and english.kind is ASR
    assert russian is None


async def test_what_a_video_costs(
    database: Database, engine: FakeEngine, pace: Pace
) -> None:
    """Nothing is asked of YouTube but the listing, and the tracks kept:
    one for a video that speaks English, two for a Russian one that
    YouTube dubbed into English, none for one with no track."""
    english = (await _videos(database, 1))[0]
    await seed_channel(database, number=2, lang=YtLang.RU)
    # Shorter than the first, and the third shorter still: the due order
    # is longest first.
    russian = await seed_video(
        database, 2, published=NOW - 10 * DAY, channel=2, minutes=9.5
    )
    bare = await seed_video(database, 3, published=NOW - 10 * DAY, minutes=9.0)
    engine.answers[english] = generated(english)
    engine.answers[russian] = {
        **dubbed(russian, "en", "ru"),
        **original_audio("ru"),
    }

    summary = await _run(database, pace)

    # Three listings of two requests; one track, two tracks, none.
    assert (summary.read, summary.requests) == (3, 3 * 2 + 1 + 2)
    assert engine.asked == [english, russian, bare]
    assert [
        url.split("v=")[1].split("&")[0] for url in engine.asked_tracks
    ] == [
        english,
        russian,
        russian,
    ]


async def test_a_video_with_a_track_stored_and_no_reading_is_completed(
    database: Database, engine: FakeEngine, pace: Pace
) -> None:
    """What the revision of v0.22.0 left: a video's readings gone and its
    stored track kept. The pass reads it at its first age and adds what
    it lacks — here nothing, YouTube having no English for it."""
    video = await _russian_video(database)
    await stored_track(database, video, lang=RU, at=NOW - HOUR)
    engine.answers[video] = {**generated(video, "ru"), **original_audio("ru")}

    summary = await _run(database, pace)

    # The listing alone: the stored track stays, with its time.
    assert (summary.read, summary.found, summary.requests) == (1, 1, 2)
    english, russian = await _both(database, video)
    assert english is None
    assert russian is not None and russian.fetched_at == NOW - HOUR
    assert engine.asked_tracks == []
    assert await _outcome(database, video) is YtSubtitleReading.FOUND


# --- the second reading ------------------------------------------------------


async def test_at_the_second_reading_a_missing_track_is_filled(
    database: Database, engine: FakeEngine, pace: Pace
) -> None:
    video = await _russian_video(database, published=NOW - 5 * DAY)
    engine.answers[video] = {**generated(video, "ru"), **original_audio("ru")}
    assert (await _run(database, pace)).found == 1

    pace.now = NOW + 23.5 * DAY
    # YouTube has dubbed the video since.
    engine.answers[video] = {
        **dubbed(video, "en", "ru"),
        **original_audio("ru"),
    }
    second = await _run(database, pace)

    assert second.read == 1
    # Only the missing track is asked for.
    assert second.requests == 3
    english, russian = await _both(database, video)
    assert english is not None and english.kind is DUB
    assert english.fetched_at == pace.now
    # The Russian row and its time are as the first reading left them.
    assert russian is not None and russian.fetched_at == NOW
    row = await reading(database, video)
    assert row is not None and row.second_outcome is YtSubtitleReading.FOUND


async def test_at_the_second_reading_a_worse_track_is_not_taken(
    database: Database, engine: FakeEngine, pace: Pace
) -> None:
    video = await _russian_video(database, published=NOW - 5 * DAY)
    engine.answers[video] = {
        **dubbed(video, "en", "ru"),
        **original_audio("ru"),
    }
    await _run(database, pace)

    pace.now = NOW + 23.5 * DAY
    # The dub is gone.
    engine.answers[video] = {**generated(video, "ru"), **original_audio("ru")}
    second = await _run(database, pace)

    assert second.read == 1
    english, russian = await _both(database, video)
    assert english is not None and english.kind is DUB
    assert english.fetched_at == NOW
    assert russian is not None and russian.fetched_at == NOW
    # The listing alone.
    assert second.requests == 2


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
    second = await _run(database, pace)

    stored = await track(database, video)
    assert stored is not None and stored.fetched_at == NOW
    # As good as stored: not asked for again, the listing alone.
    assert second.requests == 2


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
    # The error names the video the check came on, for a person to read.
    assert recorded[0].error == f"{videos[2]}: {BOT_CHECK}"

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
    recorded = await runs(database)
    # The error names the video whose track was refused.
    assert recorded[0].error == (
        f"{video}: YouTube answered {status} for the track"
    )


async def test_a_track_that_cannot_be_read_fails_the_run_naming_the_video(
    database: Database, engine: FakeEngine, pace: Pace
) -> None:
    video = (await _videos(database, 1))[0]
    engine.answers[video] = generated(video)
    engine.track_body = b"<html>a page where a track should be</html>"

    summary = await _run(database, pace)

    assert summary.outcome is YtSubtitleRunOutcome.FAILED
    assert (
        summary.error
        == f"{video}: the track's answer is not a track but <html>"
    )
    row = await reading(database, video)
    assert row is not None
    # Counted, and nothing marked: the video is still due.
    assert (row.failures, row.first_read_at) == (1, None)
    assert await _due(database) == [video]


# --- failures and refusals ---------------------------------------------------


async def test_a_failure_ends_the_run_and_marks_nothing(
    database: Database, engine: FakeEngine, pace: Pace
) -> None:
    videos = await _videos(database, 1, 2)
    engine.answers[videos[0]] = route_down()

    first = await _run(database, pace)
    # The run ends at the failure, naming the video: the second video is
    # not asked for.
    assert first.outcome is YtSubtitleRunOutcome.FAILED
    assert first.error == f"{videos[0]}: unable to download webpage"
    assert engine.asked == videos[:1]

    # The one that failed now goes after the one that never has.
    second = await _run(database, pace)
    assert second.outcome is YtSubtitleRunOutcome.FAILED
    assert engine.asked[-2:] == [videos[1], videos[0]]
    assert await _outcome(database, videos[1]) is YtSubtitleReading.NONE

    # However many times it fails by the route, the run ends on it and
    # nothing is shelved.
    for _ in range(10):
        assert (
            await _run(database, pace)
        ).outcome is YtSubtitleRunOutcome.FAILED

    row = await reading(database, videos[0])
    assert row is not None
    # One failure in each of the twelve runs so far, and nothing marked.
    assert (row.failures, row.first_read_at) == (12, None)
    assert row.verdict_failures == 0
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


async def test_a_channel_in_another_language_fails_the_run_naming_the_video(
    database: Database, engine: FakeEngine, pace: Pace
) -> None:
    await seed_channel(database, number=2, lang=YtLang.OTHER)
    video = await seed_video(database, 1, published=NOW - 10 * DAY, channel=2)
    engine.answers[video] = dubbed(video, "ar", "de")

    summary = await _run(database, pace)

    assert summary.outcome is YtSubtitleRunOutcome.FAILED
    assert summary.error is not None
    assert summary.error.startswith(f"{video}: ")
    assert "ar, de" in summary.error and "other" in summary.error
    row = await reading(database, video)
    assert row is not None
    # A failure like any other: counted, and nothing marked.
    assert (row.failures, row.first_read_at) == (1, None)
    assert await _due(database) == [video]


async def test_from_the_second_verdict_the_video_is_shelved_and_the_run_reads_on(
    database: Database,
    engine: FakeEngine,
    pace: Pace,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The backfill on, a video inside the horizon the pass cannot choose a
    track for ends one run. The next meets it again, shelves it and reads
    on to the backfill's; it is asked for again only at the second age."""
    monkeypatch.setattr(settings, "youtube_subtitles_backfill_enabled", True)
    await seed_channel(database, lang=YtLang.RU)
    new = await seed_video(database, 1, published=NOW - 10 * DAY, minutes=10)
    old = await seed_video(database, 2, published=NOW - 60 * DAY, minutes=50)
    engine.answers[new] = dubbed(new, "en", "es")
    engine.answers[old] = generated(old)

    # The first time: the run ends on it, naming the video.
    first = await _run(database, pace)
    assert first.outcome is YtSubtitleRunOutcome.FAILED
    assert first.error == (
        f"{new}: generated tracks in en, es and nothing names the video's "
        "own; no track is in the channel's language, ru"
    )
    assert engine.asked == [new]

    # The second time: the video is met first, as one that has failed
    # once is, the verdict shelves it, and the run reads on to the
    # backfill's video and its end.
    engine.asked.clear()
    second = await _run(database, pace)
    assert (second.outcome, second.read, second.found) == (
        YtSubtitleRunOutcome.COMPLETE,
        1,
        1,
    )
    assert engine.asked == [new, old]
    assert second.line().endswith(f"complete; shelved {new}")
    row = await reading(database, new)
    assert row is not None
    assert (row.failures, row.verdict_failures, row.first_read_at) == (
        2,
        2,
        None,
    )
    recorded = await runs(database)
    assert recorded[0].outcome is YtSubtitleRunOutcome.FAILED
    assert recorded[1].outcome is YtSubtitleRunOutcome.COMPLETE

    # Not before the second age from the last attempt: a day short of it,
    # nothing is asked for.
    pace.now = NOW + 27 * DAY
    engine.asked.clear()
    idle = await _run(database, pace)
    assert (idle.outcome, idle.read, engine.asked) == (
        YtSubtitleRunOutcome.COMPLETE,
        0,
        [],
    )

    # A month later it is asked for again, YouTube names a track of the
    # channel's language at last, and the video is read like any other.
    pace.now = NOW + 29 * DAY
    engine.answers[new] = dubbed(new, "ru", "en")
    read = await _run(database, pace)
    assert (read.outcome, read.found, read.shelved, engine.asked) == (
        YtSubtitleRunOutcome.COMPLETE,
        1,
        [],
        [new],
    )
    assert await _outcome(database, new) is YtSubtitleReading.FOUND
    # The video's own Russian track beside the English dub's captions.
    russian = await track(database, new, RU)
    assert russian is not None and russian.language == "ru"
    english = await track(database, new, EN)
    assert english is not None and english.language == "en"


async def test_a_shelved_video_failing_by_the_route_at_its_second_age_ends_the_run(
    database: Database,
    engine: FakeEngine,
    pace: Pace,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """At the second age a shelved video is asked for again. A failure of
    the route's there ends the run as on any video, and the video waits
    another second age from that attempt."""
    monkeypatch.setattr(settings, "youtube_subtitles_backfill_enabled", True)
    await seed_channel(database, lang=YtLang.RU)
    video = await seed_video(database, 1, published=NOW - 10 * DAY)
    engine.answers[video] = dubbed(video, "en", "es")
    assert (await _run(database, pace)).outcome is YtSubtitleRunOutcome.FAILED
    assert (await _run(database, pace)).shelved == [video]

    pace.now = NOW + 29 * DAY
    engine.answers[video] = route_down()
    failed = await _run(database, pace)
    assert failed.outcome is YtSubtitleRunOutcome.FAILED
    assert failed.error == f"{video}: unable to download webpage"
    row = await reading(database, video)
    assert row is not None
    assert (row.failures, row.verdict_failures) == (3, 2)

    # That attempt counts: a day short of another second age, nothing.
    pace.now = NOW + 56 * DAY
    engine.asked.clear()
    idle = await _run(database, pace)
    assert (idle.outcome, idle.read, engine.asked) == (
        YtSubtitleRunOutcome.COMPLETE,
        0,
        [],
    )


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


# --- the urgent queue --------------------------------------------------------


async def _queue(database: Database, *videos: str, at: datetime = NOW) -> None:
    async with database.session() as session:
        for video in videos:
            await enqueue_urgent(session, video_id=video, at=at)


async def queued(database: Database) -> list[str]:
    """The videos in the urgent queue."""
    async with database.session() as session:
        rows = await session.scalars(select(YtUrgentVideo))
    return [row.video_id for row in rows]


async def _halt(database: Database) -> None:
    """A run that ended on a bot check and that nobody has resumed."""
    async with database.session() as session:
        await record_run(
            session,
            started_at=NOW - HOUR,
            finished_at=NOW - HOUR,
            outcome=YtSubtitleRunOutcome.HALTED,
            videos_due=0,
            videos_read=0,
            found=0,
            none=0,
            unreadable=0,
            requests=2,
            bytes=0,
            error=BOT_CHECK,
        )


async def test_the_pass_reads_the_queue_first_and_keeps_a_read_video_queued(
    database: Database, engine: FakeEngine, pace: Pace
) -> None:
    """Six hours old and not due by the schedule, a queued video is read
    before those that are. One YouTube gives no track leaves the queue;
    one it gives a track stays in it, for the summaries pass."""
    due = await _videos(database, 1, 2, 3)
    young = await seed_video(database, 4, published=NOW - 6 * HOUR, minutes=1)
    engine.answers[young] = generated(young)
    await _queue(database, young)
    await _queue(database, due[1], at=NOW - HOUR)

    summary = await _run(database, pace)

    assert (summary.outcome, summary.due, summary.read, summary.found) == (
        YtSubtitleRunOutcome.COMPLETE,
        4,
        4,
        1,
    )
    # The queue's, oldest queued first; then the schedule's, longest first.
    assert engine.asked == [due[1], young, due[0], due[2]]
    assert await queued(database) == [young]
    row = await reading(database, young)
    assert row is not None
    assert (row.urgent_read_at, row.urgent_outcome, row.first_read_at) == (
        NOW,
        YtSubtitleReading.FOUND,
        None,
    )


async def test_with_the_day_spent_a_queued_video_waits_queued(
    database: Database,
    engine: FakeEngine,
    pace: Pace,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A queued video is held by the ceiling as any other, and stays
    queued for the run that has room."""
    video = (await _videos(database, 1, published=NOW - 6 * HOUR))[0]
    await _queue(database, video)
    monkeypatch.setattr(settings, "youtube_subtitles_daily_videos", 0)

    held = await _run(database, pace)

    assert (held.due, held.read, held.note, engine.asked) == (
        1,
        0,
        "the day's ceiling is spent",
        [],
    )
    assert await queued(database) == [video]

    monkeypatch.setattr(settings, "youtube_subtitles_daily_videos", 1_000)
    read = await _run(database, pace)

    assert (read.read, read.none, engine.asked) == (1, 1, [video])
    assert await queued(database) == []


async def test_while_halted_a_queued_video_stays_queued(
    database: Database, engine: FakeEngine, pace: Pace
) -> None:
    video = (await _videos(database, 1, published=NOW - 6 * HOUR))[0]
    await _queue(database, video)
    await _halt(database)

    halted = await _run(database, pace)

    assert (halted.outcome, engine.asked) == (YtSubtitleRunOutcome.HALTED, [])
    assert await queued(database) == [video]


async def test_a_failure_on_a_queued_video_leaves_it_queued(
    database: Database, engine: FakeEngine, pace: Pace
) -> None:
    video = (await _videos(database, 1, published=NOW - 6 * HOUR))[0]
    await _queue(database, video)
    engine.answers[video] = route_down()

    failed = await _run(database, pace)

    assert failed.outcome is YtSubtitleRunOutcome.FAILED
    assert await queued(database) == [video]


# --- a reading by hand -------------------------------------------------------


async def _fetch(
    database: Database, pace: Pace, video: str
) -> SubtitlesSummary:
    return await fetch_video_subtitles(
        database, video, clock=pace.clock, sleep=pace.sleep
    )


async def test_a_video_is_fetched_by_hand_however_young_under_ceilings_at_zero(
    database: Database,
    engine: FakeEngine,
    pace: Pace,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "youtube_subtitles_daily_videos", 0)
    monkeypatch.setattr(settings, "youtube_subtitles_run_videos", 0)
    video = (await _videos(database, 1, published=NOW - 6 * HOUR))[0]
    engine.answers[video] = generated(video)

    summary = await _fetch(database, pace, video)

    assert (summary.outcome, summary.due, summary.read, summary.found) == (
        YtSubtitleRunOutcome.COMPLETE,
        1,
        1,
        1,
    )
    assert engine.asked == [video]
    # The gap before the track, as in any reading.
    assert pace.slept == [3.0]
    assert (summary.requests, summary.bytes) == (3, len(BODY))
    assert (await track(database, video)) is not None
    row = await reading(database, video)
    assert row is not None
    assert (row.urgent_read_at, row.urgent_outcome, row.first_read_at) == (
        NOW,
        YtSubtitleReading.FOUND,
        None,
    )
    recorded = await runs(database)
    assert len(recorded) == 1
    assert (
        recorded[0].outcome,
        recorded[0].videos_due,
        recorded[0].videos_read,
        recorded[0].found,
        recorded[0].requests,
        recorded[0].bytes,
    ) == (
        YtSubtitleRunOutcome.COMPLETE,
        1,
        1,
        1,
        3,
        len(BODY),
    )
    # The scheduled first reading is still the video's at its age.
    assert await _due(database) == []
    async with database.session() as session:
        _, later = await due_videos(session, now=NOW + 43 * HOUR, limit=100)
    assert [due.video_id for due in later] == [video]


async def test_a_fetched_video_past_its_first_age_is_owed_no_scheduled_reading(
    database: Database, engine: FakeEngine, pace: Pace
) -> None:
    video = (await _videos(database, 1))[0]
    engine.answers[video] = generated(video)

    assert (await _fetch(database, pace, video)).found == 1

    row = await reading(database, video)
    assert row is not None
    assert (row.first_read_at, row.urgent_read_at) == (NOW, NOW)
    assert await _due(database) == []


async def test_a_video_nobody_stored_is_not_fetched(
    database: Database, engine: FakeEngine, pace: Pace
) -> None:
    with pytest.raises(YtVideoLookupError, match=f"no video {video_id(9)}"):
        await _fetch(database, pace, video_id(9))

    assert engine.asked == []
    assert await runs(database) == []


async def test_a_broadcast_that_has_not_ended_is_not_fetched(
    database: Database, engine: FakeEngine, pace: Pace
) -> None:
    live = await seed_video(
        database,
        1,
        published=NOW - 5 * DAY,
        broadcast={
            "actualStartTime": (NOW - 3 * HOUR).strftime("%Y-%m-%dT%H:%M:%SZ")
        },
    )

    with pytest.raises(YtVideoLookupError, match="broadcast has not ended"):
        await _fetch(database, pace, live)

    assert engine.asked == []
    assert await runs(database) == []


async def test_while_halted_a_fetch_asks_for_nothing_and_says_so(
    database: Database, engine: FakeEngine, pace: Pace
) -> None:
    video = (await _videos(database, 1))[0]
    await _halt(database)

    summary = await _fetch(database, pace, video)

    assert (summary.outcome, summary.read, engine.asked) == (
        YtSubtitleRunOutcome.HALTED,
        0,
        [],
    )
    assert summary.error is not None and summary.error.startswith(
        "halted since"
    )
    assert [run.outcome for run in await runs(database)] == [
        YtSubtitleRunOutcome.HALTED,
        YtSubtitleRunOutcome.HALTED,
    ]


async def test_with_the_month_s_budget_spent_a_fetch_asks_for_nothing(
    database: Database, engine: FakeEngine, pace: Pace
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

    summary = await _fetch(database, pace, video)

    assert (summary.read, summary.note, engine.asked) == (
        0,
        "the month's budget is spent",
        [],
    )
    recorded = await runs(database)
    assert (len(recorded), recorded[-1].videos_read) == (2, 0)


async def test_a_bot_check_met_by_a_fetch_halts_every_later_run(
    database: Database, engine: FakeEngine, pace: Pace
) -> None:
    video = (await _videos(database, 1))[0]
    engine.answers[video] = bot_check(video)

    summary = await _fetch(database, pace, video)

    assert (summary.outcome, summary.error) == (
        YtSubtitleRunOutcome.HALTED,
        f"{video}: {BOT_CHECK}",
    )
    assert await reading(database, video) is None

    # The next scheduled run asks for nothing until a person resumes it.
    engine.asked.clear()
    later = await _run(database, pace)
    assert (later.outcome, engine.asked) == (YtSubtitleRunOutcome.HALTED, [])


async def test_a_fetch_leaves_the_queue_only_where_no_track_was_found(
    database: Database, engine: FakeEngine, pace: Pace
) -> None:
    videos = await _videos(database, 1, 2, 3, published=NOW - 6 * HOUR)
    await _queue(database, *videos)
    engine.answers[videos[0]] = generated(videos[0])
    engine.answers[videos[2]] = refusal(videos[2], "Private video")

    found = await _fetch(database, pace, videos[0])
    none = await _fetch(database, pace, videos[1])
    refused = await _fetch(database, pace, videos[2])

    assert (found.found, none.none, refused.unreadable) == (1, 1, 1)
    assert await queued(database) == [videos[0]]
    row = await reading(database, videos[2])
    assert row is not None
    assert (row.urgent_outcome, row.reason) == (
        YtSubtitleReading.UNREADABLE,
        "Private video",
    )


async def test_a_failure_by_the_route_fails_the_fetch_naming_the_video(
    database: Database, engine: FakeEngine, pace: Pace
) -> None:
    video = (await _videos(database, 1))[0]
    engine.answers[video] = route_down()

    summary = await _fetch(database, pace, video)

    assert (summary.outcome, summary.error) == (
        YtSubtitleRunOutcome.FAILED,
        f"{video}: unable to download webpage",
    )
    row = await reading(database, video)
    assert row is not None and (row.failures, row.urgent_read_at) == (1, None)


async def test_with_no_route_a_fetch_refuses_before_any_request_and_any_run(
    database: Database,
    monkeypatch: pytest.MonkeyPatch,
    pace: Pace,
    pace_settings: None,
) -> None:
    video = (await _videos(database, 1))[0]
    monkeypatch.setattr(settings, "proxy_host", None)

    with pytest.raises(NoRoute):
        await _fetch(database, pace, video)

    assert await runs(database) == []
