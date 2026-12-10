"""`itgraph yt subtitles`: the pass, the resume, the skip, and the print.

Against the throwaway database, with the engine faked behind its seam
and the track served by a mock transport: printing, the command reaches
nothing beyond the database; reading, it reaches the fake alone. Sync
tests, as the other CLI tests are — the command runs its own event loop.
"""

import asyncio
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from conftest import FIXTURES
from sqlalchemy import func, select
from test_yt_subtitles_pass import (
    FakeEngine,
    bot_check,
    generated,
    route_down,
)
from typer.testing import CliRunner
from yt_subtitles_seed import LINES, due_video, seed_channel, seed_video
from ytfakes import video_id

from itgraph.cli import SKIPPED_BY_OPERATOR, _when, app
from itgraph.config import ProxyType, settings
from itgraph.db.models import (
    YtQuotaDay,
    YtSubtitleKind,
    YtSubtitleLang,
    YtSubtitleRead,
    YtSubtitleReading,
    YtSubtitleRun,
    YtSubtitleRunOutcome,
)
from itgraph.db.session import Database
from itgraph.db.yt_subtitles import record_reading, record_run, store_track
from itgraph.yt import subtitles
from itgraph.yt.subtitles import BOT_CHECK

runner = CliRunner()
BODY = (FIXTURES / "subtitles_track.xml").read_bytes()
# The command reads the clock itself, as the schedule makes it, so the
# seed's clock stands still for nothing: read when the module is. Ten days
# before it a video is due its first reading and inside the poll loop's
# horizon, whenever the suite runs — pinned to a date, the videos left the
# horizon and nothing was due any more.
NOW = datetime.now(UTC).replace(second=0, microsecond=0)
DAY = timedelta(days=1)
PUBLISHED = NOW - 10 * DAY


@pytest.fixture
def engine(monkeypatch: pytest.MonkeyPatch, cli_database: str) -> FakeEngine:
    """The pass's seam, behind a fake; and a route, so the command runs."""
    fake = FakeEngine()
    monkeypatch.setattr(subtitles, "build_engine", lambda logger, spent: fake)
    monkeypatch.setattr(
        subtitles,
        "track_client",
        lambda proxy: httpx.AsyncClient(
            transport=httpx.MockTransport(
                lambda request: httpx.Response(fake.track_status, content=BODY)
            )
        ),
    )
    for name, value in (
        ("youtube_subtitles_daily_videos", 1_000),
        ("proxy_type", ProxyType.SOCKS5),
        ("proxy_host", "proxy.invalid"),
        ("proxy_port", 1080),
    ):
        monkeypatch.setattr(settings, name, value)
    return fake


async def _seed(
    url: str,
    *numbers: int,
    outcomes: dict[int, YtSubtitleReading] | None = None,
    russian: bool = False,
) -> None:
    """A seed channel and its videos ten days old, the lowest number the
    longest — so that the due order is the order of the numbers, whatever
    the planner does with videos of one length — each with the reading
    ``outcomes`` gives it, and a stored track where that reading found one:
    an English one, and with ``russian`` a Russian one beside it."""
    database = Database(url)
    try:
        await seed_channel(database)
        for number in numbers:
            video = await seed_video(
                database, number, published=PUBLISHED, minutes=20 - number
            )
            outcome = (outcomes or {}).get(number)
            if outcome is None:
                continue
            async with database.session() as session:
                await record_reading(
                    session,
                    video=due_video(video, PUBLISHED),
                    outcome=outcome,
                    at=NOW,
                    reason=(
                        "Private video"
                        if outcome is YtSubtitleReading.UNREADABLE
                        else None
                    ),
                )
                if outcome is YtSubtitleReading.FOUND:
                    await store_track(
                        session,
                        video_id=video,
                        lang=YtSubtitleLang.EN,
                        language="en",
                        kind=YtSubtitleKind.ASR,
                        lines=LINES,
                        at=NOW,
                    )
                    if russian:
                        await store_track(
                            session,
                            video_id=video,
                            lang=YtSubtitleLang.RU,
                            language="ru",
                            kind=YtSubtitleKind.ASR,
                            lines=LINES,
                            at=NOW,
                        )
    finally:
        await database.dispose()


def _seeded(
    url: str,
    *numbers: int,
    outcomes: dict[int, YtSubtitleReading] | None = None,
    russian: bool = False,
) -> None:
    asyncio.run(_seed(url, *numbers, outcomes=outcomes, russian=russian))


def _count(url: str, model: Any) -> int:
    async def run() -> int:
        database = Database(url)
        try:
            async with database.session() as session:
                return int(
                    await session.scalar(
                        select(func.count()).select_from(model)
                    )
                    or 0
                )
        finally:
            await database.dispose()

    return asyncio.run(run())


def _row(url: str, video: str) -> YtSubtitleRead | None:
    async def run() -> YtSubtitleRead | None:
        database = Database(url)
        try:
            async with database.session() as session:
                return await session.get(YtSubtitleRead, video)
        finally:
            await database.dispose()

    return asyncio.run(run())


def _halted(url: str) -> None:
    async def run() -> None:
        database = Database(url)
        try:
            async with database.session() as session:
                await record_run(
                    session,
                    started_at=NOW,
                    finished_at=NOW,
                    outcome=YtSubtitleRunOutcome.HALTED,
                    videos_due=1,
                    videos_read=0,
                    found=0,
                    none=0,
                    unreadable=0,
                    requests=1,
                    bytes=0,
                    error=BOT_CHECK,
                )
        finally:
            await database.dispose()

    asyncio.run(run())


# --- printing ----------------------------------------------------------------


def test_by_link_prints_the_track_and_its_lines(
    cli_database: str, engine: FakeEngine
) -> None:
    _seeded(cli_database, 1, outcomes={1: YtSubtitleReading.FOUND})
    link = f"https://www.youtube.com/watch?v={video_id(1)}"

    result = runner.invoke(app, ["yt", "subtitles", link])

    assert result.exit_code == 0
    out = result.output
    assert (
        f"{video_id(1)} - English, en, generated - read {_when(NOW)}"
        " - 2 line(s)"
    ) in out
    assert "[0:00] An invented line." in out
    assert "[0:01] Another, to have two." in out
    # Nothing beyond the database.
    assert engine.asked == []


def test_a_video_with_two_tracks_prints_the_english_one_first(
    cli_database: str, engine: FakeEngine
) -> None:
    video = video_id(1)
    _seeded(
        cli_database, 1, outcomes={1: YtSubtitleReading.FOUND}, russian=True
    )

    result = runner.invoke(app, ["yt", "subtitles", video])

    assert result.exit_code == 0
    english = f"{video} - English, en, generated - read {_when(NOW)}"
    russian = f"{video} - Russian, ru, generated - read {_when(NOW)}"
    out = result.output
    assert english in out and russian in out
    # Each track with its lines, the English track first.
    assert out.index(english) < out.index(russian)
    assert out.count("An invented line.") == 2
    assert engine.asked == []


def test_a_line_past_an_hour_shows_it(
    cli_database: str, engine: FakeEngine
) -> None:
    from itgraph.cli import _clock

    assert _clock(3_723_004) == "1:02:03"
    assert _clock(61_500) == "1:01"


def test_nothing_read_yet_says_so(
    cli_database: str, engine: FakeEngine
) -> None:
    _seeded(cli_database, 1)

    result = runner.invoke(app, ["yt", "subtitles", video_id(1)])

    assert result.exit_code == 0
    assert "no subtitles of this video have been read" in result.output


def test_none_and_unplayable_say_why(
    cli_database: str, engine: FakeEngine
) -> None:
    _seeded(
        cli_database,
        1,
        2,
        outcomes={1: YtSubtitleReading.NONE, 2: YtSubtitleReading.UNREADABLE},
    )

    none = runner.invoke(app, ["yt", "subtitles", video_id(1)])
    refused = runner.invoke(app, ["yt", "subtitles", video_id(2)])

    assert (none.exit_code, refused.exit_code) == (0, 0)
    assert "no subtitle track on YouTube" in none.output
    assert "will not be served: Private video" in refused.output


def test_a_video_nobody_stored_says_so(
    cli_database: str, engine: FakeEngine
) -> None:
    result = runner.invoke(app, ["yt", "subtitles", video_id(9)])

    assert result.exit_code == 0
    assert "no such video is stored" in result.output


# --- the flags ---------------------------------------------------------------


def test_skip_records_the_video_and_no_run_asks_for_it_again(
    cli_database: str, engine: FakeEngine
) -> None:
    _seeded(cli_database, 1)

    result = runner.invoke(app, ["yt", "subtitles", "--skip", video_id(1)])

    assert result.exit_code == 0
    assert SKIPPED_BY_OPERATOR in result.output
    assert engine.asked == []
    row = _row(cli_database, video_id(1))
    assert row is not None
    assert row.first_outcome is YtSubtitleReading.UNREADABLE
    assert row.second_outcome is YtSubtitleReading.UNREADABLE
    assert row.reason == SKIPPED_BY_OPERATOR

    again = runner.invoke(app, ["yt", "subtitles"])
    assert again.exit_code == 0
    assert engine.asked == []


def test_skip_of_a_video_nobody_stored_fails(
    cli_database: str, engine: FakeEngine
) -> None:
    result = runner.invoke(app, ["yt", "subtitles", "--skip", video_id(9)])

    assert result.exit_code == 1
    assert "no video" in result.output


def test_resume_ends_the_halt_and_the_next_run_reads(
    cli_database: str, engine: FakeEngine
) -> None:
    _seeded(cli_database, 1)
    _halted(cli_database)
    engine.answers[video_id(1)] = generated(video_id(1))

    # While halted, the pass asks for nothing.
    halted = runner.invoke(app, ["yt", "subtitles"])
    assert halted.exit_code == 0 and "halted" in halted.output
    assert engine.asked == []

    resumed = runner.invoke(app, ["yt", "subtitles", "--resume"])

    assert resumed.exit_code == 0
    # Both rows: the run that stopped and the one that recorded itself stopped.
    assert "resumed: 2 halted run(s)" in resumed.output
    after = runner.invoke(app, ["yt", "subtitles"])
    assert after.exit_code == 0
    assert engine.asked == [video_id(1)]


def test_resume_with_nothing_halted_says_so(
    cli_database: str, engine: FakeEngine
) -> None:
    result = runner.invoke(app, ["yt", "subtitles", "--resume"])

    assert result.exit_code == 0
    assert "nothing to resume" in result.output


def test_the_flags_refuse_what_they_cannot_go_with(
    cli_database: str, engine: FakeEngine
) -> None:
    bare = runner.invoke(app, ["yt", "subtitles", "--skip"])
    both = runner.invoke(
        app, ["yt", "subtitles", "--resume", "--skip", video_id(1)]
    )
    printing = runner.invoke(
        app, ["yt", "subtitles", video_id(1), "--limit", "3"]
    )

    assert bare.exit_code != 0 and "--skip names a video" in bare.output
    assert both.exit_code != 0 and "goes alone" in both.output
    assert printing.exit_code != 0 and "not for printing" in printing.output


# --- the pass by the command -------------------------------------------------


def test_the_command_runs_the_pass(
    cli_database: str, engine: FakeEngine
) -> None:
    _seeded(cli_database, 1, 2)
    for number in (1, 2):
        engine.answers[video_id(number)] = generated(video_id(number))

    result = runner.invoke(app, ["yt", "subtitles"])

    assert result.exit_code == 0
    assert "due 2, read 2, found 2, none 0, unreadable 0" in result.output
    assert "complete" in result.output
    assert engine.asked == [video_id(1), video_id(2)]
    assert _count(cli_database, YtSubtitleRun) == 1


def test_the_command_runs_the_pass_by_hand_under_a_limit(
    cli_database: str, engine: FakeEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    _seeded(cli_database, 1, 2, 3)
    monkeypatch.setattr(settings, "youtube_subtitles_daily_videos", 0)

    result = runner.invoke(app, ["yt", "subtitles", "--limit", "2"])

    assert result.exit_code == 0
    assert "due 3, read 2" in result.output
    assert engine.asked == [video_id(1), video_id(2)]


def test_a_halted_run_says_how_to_resume_and_raises_nothing(
    cli_database: str, engine: FakeEngine
) -> None:
    """The schedule must not fail: the monitoring says it instead."""
    _seeded(cli_database, 1)
    engine.answers[video_id(1)] = bot_check(video_id(1))

    result = runner.invoke(app, ["yt", "subtitles"])

    assert result.exit_code == 0
    assert "halted" in result.output
    assert "--resume" in result.output


def test_a_failed_run_says_why_and_raises_nothing(
    cli_database: str, engine: FakeEngine
) -> None:
    _seeded(cli_database, 1)
    engine.answers[video_id(1)] = route_down()

    result = runner.invoke(app, ["yt", "subtitles"])

    assert result.exit_code == 0
    assert "failed" in result.output


def test_with_no_route_the_command_refuses_before_any_request(
    cli_database: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The real ``build_engine``: no proxy, no request, a sentence, exit 1."""
    _seeded(cli_database, 1)
    monkeypatch.setattr(settings, "proxy_host", None)

    result = runner.invoke(app, ["yt", "subtitles"])

    assert result.exit_code == 1
    assert "PROXY_HOST" in result.output
    assert _count(cli_database, YtSubtitleRun) == 0
    assert _count(cli_database, YtQuotaDay) == 0
