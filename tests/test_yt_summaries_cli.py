"""`itgraph yt summarize`: the pass, the resume, the retry, and the print.

Against the throwaway database, with the provider standing behind its
address: printing, resuming and retrying, the command reaches nothing
beyond the database; running, it reaches the stand-in alone. Sync tests,
as the other CLI tests are — the command runs its own event loop.
"""

import asyncio
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from typer.testing import CliRunner
from yt_summaries_fakes import (
    MODEL,
    NOW,
    Provider,
    answered,
    refused,
    use_provider,
)
from yt_summaries_seed import (
    READ_AT,
    record,
    runs,
    seed,
    seed_video,
    summary,
    written,
)
from ytfakes import video_id

from itgraph.cli import app
from itgraph.config import settings
from itgraph.db import session as db_session
from itgraph.db.models import YtSubtitleLang, YtSummaryRunOutcome
from itgraph.db.session import Database
from itgraph.db.yt_summaries import DueVideo, record_refusal, record_run

runner = CliRunner()
LINK = "https://www.youtube.com/watch?v=fakevid0001"
# The command reads the clock itself, as the schedule makes it, so the seed's
# clock stands still for nothing here: its videos are published ten days
# before the moment this module is read, inside the poll loop's horizon
# whenever the suite runs — at the seed's own date they left it, and nothing
# was due any more.
TODAY = datetime.now(UTC)


@pytest.fixture
def provider(monkeypatch: pytest.MonkeyPatch) -> Provider:
    fake = use_provider(monkeypatch)
    # No real pause between the stand-in's answers.
    monkeypatch.setattr(settings, "youtube_summaries_gap_seconds", 0.0)
    return fake


@pytest.fixture
def ceilings(monkeypatch: pytest.MonkeyPatch) -> None:
    """The ceilings as an operator raises them: the day's and the month's
    are open, where their defaults ask for nothing."""
    monkeypatch.setattr(settings, "youtube_summaries_daily_videos", 1_000)
    monkeypatch.setattr(
        settings, "youtube_summaries_monthly_tokens", 1_000_000
    )


def _seeding(url: str, body: Any) -> None:
    """``body(database)`` over the throwaway database, in a loop of its own."""

    async def run() -> None:
        database = Database(url)
        try:
            await body(database)
        finally:
            await database.dispose()

    asyncio.run(run())


async def _seed(database: Database, *numbers: int) -> list[str]:
    """Videos of the seed channel, the lowest number the longest: the due
    order is the order of the numbers. Each is published ten days before
    ``TODAY``, wherever the seed's own clock stands."""
    age = NOW - TODAY + timedelta(days=10)
    for number in numbers:
        await seed(
            database,
            number,
            minutes=10.0 + len(numbers) - number,
            age=age,
        )
    return [video_id(number) for number in numbers]


def _seeded(url: str, *numbers: int) -> list[str]:
    videos: list[str] = []

    async def body(database: Database) -> None:
        videos.extend(await _seed(database, *numbers))

    _seeding(url, body)
    return videos


def _count(url: str) -> int:
    recorded: list[Any] = []

    async def body(database: Database) -> None:
        recorded.extend(await runs(database))

    _seeding(url, body)
    return len(recorded)


# --- the read-back ---------------------------------------------------------


def test_by_link_prints_the_summary_with_its_track_its_model_and_its_moment(
    cli_database: str, provider: Provider
) -> None:
    video = _seeded(cli_database, 1)[0]

    async def body(database: Database) -> None:
        await written(
            database, video, lang=YtSubtitleLang.EN, read_at=READ_AT, at=NOW
        )

    _seeding(cli_database, body)

    result = runner.invoke(app, ["yt", "summarize", LINK])

    assert result.exit_code == 0, result.output
    assert result.output.splitlines() == [
        (
            f"{video} - English track read 2026-12-05 12:27 UTC - {MODEL}"
            " - 400 + 60 tokens - summarized 2026-12-06 12:27 UTC"
        ),
        "An invented summary.",
    ]
    # Nothing beyond the database.
    assert provider.requests == []


def test_by_link_prints_the_russian_text_beside_the_summary(
    cli_database: str, provider: Provider
) -> None:
    """A summary written since the Russian text was asked for: the same
    in Russian, printed after it."""
    video = _seeded(cli_database, 1)[0]

    async def body(database: Database) -> None:
        await written(
            database,
            video,
            lang=YtSubtitleLang.EN,
            read_at=READ_AT,
            in_russian="Выдуманная аннотация.",
            at=NOW,
        )

    _seeding(cli_database, body)

    result = runner.invoke(app, ["yt", "summarize", LINK])

    assert result.exit_code == 0, result.output
    assert result.output.splitlines() == [
        (
            f"{video} - English track read 2026-12-05 12:27 UTC - {MODEL}"
            " - 400 + 60 tokens - summarized 2026-12-06 12:27 UTC"
        ),
        "An invented summary.",
        "In Russian: Выдуманная аннотация.",
    ]
    assert provider.requests == []


def test_by_id_prints_a_refusal_and_its_reason(
    cli_database: str, provider: Provider
) -> None:
    video = _seeded(cli_database, 1)[0]

    async def body(database: Database) -> None:
        async with database.session() as session:
            await record_refusal(
                session,
                video=DueVideo(
                    video_id=video,
                    lang=YtSubtitleLang.EN,
                    track_read_at=READ_AT,
                ),
                at=NOW,
                reason="An invented reason.",
                asked=True,
            )

    _seeding(cli_database, body)

    result = runner.invoke(app, ["yt", "summarize", video])

    assert result.exit_code == 0, result.output
    assert result.output.strip() == (
        f"{video}: refused 2026-12-06 12:27 UTC - An invented reason."
    )
    assert provider.requests == []


def test_a_video_never_summarized_says_no_summary_is_stored(
    cli_database: str, provider: Provider
) -> None:
    video = _seeded(cli_database, 1)[0]

    result = runner.invoke(app, ["yt", "summarize", video])

    assert result.exit_code == 0, result.output
    assert result.output.strip() == "no summary of this video is stored"


def test_a_video_that_is_not_stored_says_so(
    cli_database: str, provider: Provider
) -> None:
    result = runner.invoke(app, ["yt", "summarize", video_id(99)])

    assert result.exit_code == 0, result.output
    assert result.output.strip() == f"{video_id(99)}: no such video is stored"


# --- the pass by the command -----------------------------------------------


def test_the_command_runs_the_pass(
    cli_database: str, provider: Provider, ceilings: None
) -> None:
    _seeded(cli_database, 1, 2)
    provider.answers = [answered()]

    result = runner.invoke(app, ["yt", "summarize"])

    assert result.exit_code == 0, result.output
    assert result.output.strip() == (
        f"due 2, summarized 2, refused 0, requests 2, tokens {2 * 460}, complete"
    )
    assert len(provider.requests) == 2
    assert _count(cli_database) == 1


def test_the_command_runs_the_pass_by_hand_under_both_ceilings_at_zero(
    cli_database: str, provider: Provider
) -> None:
    """The pilot's door: ``--limit 3`` with the ceilings where a fresh
    deployment leaves them."""
    _seeded(cli_database, *range(1, 6))
    provider.answers = [answered()]

    result = runner.invoke(app, ["yt", "summarize", "--limit", "3"])

    assert result.exit_code == 0, result.output
    assert result.output.strip() == (
        "due 5, summarized 3, refused 0, requests 3, tokens 1380, complete"
    )
    assert len(provider.requests) == 3


def test_a_halted_run_says_how_to_resume_and_raises_nothing(
    cli_database: str, provider: Provider, ceilings: None
) -> None:
    """The schedule must not fail: the monitoring says it instead."""
    _seeded(cli_database, 1)
    provider.answers = [refused(401)]

    result = runner.invoke(app, ["yt", "summarize"])

    assert result.exit_code == 0, result.output
    assert "halted" in result.output
    assert "Nothing more is asked until `itgraph yt summarize --resume`" in (
        result.output
    )


def test_a_failed_run_says_why_and_raises_nothing(
    cli_database: str, provider: Provider, ceilings: None
) -> None:
    _seeded(cli_database, 1)
    provider.answers = [refused(500)]

    result = runner.invoke(app, ["yt", "summarize"])

    assert result.exit_code == 0, result.output
    assert "failed: fakevid0001" in result.output


def test_with_no_key_the_command_refuses_before_any_request_and_any_run(
    cli_database: str,
    provider: Provider,
    ceilings: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _seeded(cli_database, 1)
    monkeypatch.setattr(settings, "youtube_summaries_api_key", None)

    result = runner.invoke(app, ["yt", "summarize"])

    assert result.exit_code == 1
    assert "youtube_summaries_api_key" in result.output
    assert provider.requests == []
    assert _count(cli_database) == 0


def test_a_refused_combination_of_the_options_is_refused(
    cli_database: str, provider: Provider
) -> None:
    together = {
        "resume and a limit": ["--resume", "--limit", "3"],
        "resume and a retry": ["--resume", "--retry", video_id(1)],
        "retry and a limit": ["--limit", "3", "--retry", video_id(1)],
        "retry and a video": ["--retry", video_id(1), video_id(2)],
        "limit and a video": ["--limit", "3", video_id(1)],
    }

    for refused_together, options in together.items():
        result = runner.invoke(app, ["yt", "summarize", *options])

        assert result.exit_code != 0, refused_together
        assert "goes alone" in result.output or "not for printing" in (
            result.output
        ), refused_together


# --- the resume ------------------------------------------------------------


def test_resume_ends_the_halt_and_the_next_run_asks(
    cli_database: str, provider: Provider, ceilings: None
) -> None:
    _seeded(cli_database, 1)

    async def body(database: Database) -> None:
        async with database.session() as session:
            await record_run(
                session,
                started_at=NOW,
                finished_at=NOW,
                outcome=YtSummaryRunOutcome.HALTED,
                videos_due=1,
                videos_summarized=0,
                videos_refused=0,
                requests=1,
                input_tokens=0,
                output_tokens=0,
                error="An invented halt.",
                wait_until=None,
            )

    _seeding(cli_database, body)
    provider.answers = [answered()]

    ended = runner.invoke(app, ["yt", "summarize", "--resume"])
    assert ended.exit_code == 0, ended.output
    assert (
        ended.output.strip() == "resumed: 1 halted run(s), the next one asks"
    )

    later = runner.invoke(app, ["yt", "summarize"])

    assert later.exit_code == 0, later.output
    assert "summarized 1" in later.output and "complete" in later.output
    assert len(provider.requests) == 1


def test_nothing_to_resume_says_so(
    cli_database: str, provider: Provider
) -> None:
    result = runner.invoke(app, ["yt", "summarize", "--resume"])

    assert result.exit_code == 0, result.output
    assert result.output.strip() == "nothing to resume: no run is halted"


# --- a retry ---------------------------------------------------------------


def test_retry_brings_a_refused_video_back(
    cli_database: str, provider: Provider, ceilings: None
) -> None:
    video = _seeded(cli_database, 1)[0]

    async def refused_once(database: Database) -> None:
        async with database.session() as session:
            await record_refusal(
                session,
                video=DueVideo(
                    video_id=video,
                    lang=YtSubtitleLang.EN,
                    track_read_at=READ_AT,
                ),
                at=NOW,
                reason="An invented reason.",
                asked=True,
            )

    _seeding(cli_database, refused_once)
    provider.answers = [refused(400)]

    held = runner.invoke(app, ["yt", "summarize"])
    assert "due 0" in held.output and provider.requests == []

    again = runner.invoke(app, ["yt", "summarize", "--retry", LINK])

    assert again.exit_code == 0, again.output
    assert (
        again.output.strip()
        == f"{video}: no longer refused; the next run finds it due"
    )
    assert provider.requests == []

    provider.answers = [answered()]
    after = runner.invoke(app, ["yt", "summarize"])

    assert "summarized 1" in after.output
    assert len(provider.requests) == 1


def test_retry_without_a_video_is_refused(cli_database: str) -> None:
    result = runner.invoke(app, ["yt", "summarize", "--retry"])

    assert result.exit_code != 0


def test_retry_for_a_video_that_is_not_stored_changes_nothing(
    cli_database: str, provider: Provider
) -> None:
    result = runner.invoke(app, ["yt", "summarize", "--retry", video_id(99)])

    assert result.exit_code == 1
    assert f"no video {video_id(99)} is stored" in result.output
    assert provider.requests == []

    async def body(database: Database) -> None:
        assert await record(database, video_id(99)) is None
        assert await summary(database, video_id(99)) is None

    _seeding(cli_database, body)


# --- a summary by hand -------------------------------------------------------


def test_fetch_summarizes_one_video_under_ceilings_at_zero(
    cli_database: str, provider: Provider, monkeypatch: pytest.MonkeyPatch
) -> None:
    _seeded(cli_database, 1, 2)
    monkeypatch.setattr(settings, "youtube_summaries_daily_videos", 0)
    monkeypatch.setattr(settings, "youtube_summaries_monthly_tokens", 0)
    monkeypatch.setattr(settings, "youtube_summaries_run_minutes", 0)
    monkeypatch.setattr(settings, "youtube_summaries_backfill_enabled", False)
    provider.answers = [answered("By hand.")]

    result = runner.invoke(app, ["yt", "summarize", "--fetch", LINK])

    assert result.exit_code == 0, result.output
    assert (
        "due 1, summarized 1, refused 0, requests 1, tokens 460, complete"
        in result.output
    )
    assert "By hand." in result.output
    assert len(provider.requests) == 1
    assert _count(cli_database) == 1


def test_fetch_refuses_contradictory_options_and_non_youtube_before_db(
    cli_database: str, provider: Provider, monkeypatch: pytest.MonkeyPatch
) -> None:
    def refuse(*args: object, **kwargs: object) -> object:
        raise AssertionError("a refused fetch reached the database")

    monkeypatch.setattr(db_session, "Database", refuse)
    together = {
        "a limit": ["--fetch", LINK, "--limit", "1"],
        "a resume": ["--fetch", LINK, "--resume"],
        "a retry": ["--fetch", LINK, "--retry", video_id(1)],
        "a video to print": ["--fetch", LINK, video_id(2)],
        "a post": ["--fetch", "https://t.me/fake_channel_3/10"],
    }

    for refused_together, options in together.items():
        result = runner.invoke(app, ["yt", "summarize", *options])

        assert result.exit_code != 0, refused_together
        assert "goes alone" in result.output or "names a video" in (
            result.output
        ), refused_together
    assert provider.requests == []


def test_fetch_rejects_unknown_or_trackless_video_before_provider(
    cli_database: str, provider: Provider
) -> None:
    async def body(database: Database) -> None:
        await seed_video(database, 1)

    _seeding(cli_database, body)

    missing = runner.invoke(app, ["yt", "summarize", "--fetch", video_id(99)])
    trackless = runner.invoke(app, ["yt", "summarize", "--fetch", video_id(1)])

    assert missing.exit_code == 1
    assert f"no video {video_id(99)} is stored" in missing.output
    assert trackless.exit_code == 1
    assert "no searchable track" in trackless.output
    assert provider.requests == []
    assert _count(cli_database) == 0


def test_fetch_without_key_refuses_before_any_run(
    cli_database: str, provider: Provider, monkeypatch: pytest.MonkeyPatch
) -> None:
    _seeded(cli_database, 1)
    monkeypatch.setattr(settings, "youtube_summaries_api_key", None)

    result = runner.invoke(app, ["yt", "summarize", "--fetch", LINK])

    assert result.exit_code == 1
    assert "youtube_summaries_api_key" in result.output
    assert provider.requests == []
    assert _count(cli_database) == 0


def test_fetch_already_summarized_or_refused_reports_status_without_request(
    cli_database: str, provider: Provider
) -> None:
    videos = _seeded(cli_database, 1, 2)

    async def body(database: Database) -> None:
        await written(
            database,
            videos[0],
            lang=YtSubtitleLang.EN,
            read_at=READ_AT,
            at=NOW,
        )
        async with database.session() as session:
            await record_refusal(
                session,
                video=DueVideo(
                    video_id=videos[1],
                    lang=YtSubtitleLang.EN,
                    track_read_at=READ_AT,
                ),
                at=NOW,
                reason="An invented reason.",
                asked=True,
            )

    _seeding(cli_database, body)

    already_sum = runner.invoke(app, ["yt", "summarize", "--fetch", videos[0]])
    already_ref = runner.invoke(app, ["yt", "summarize", "--fetch", videos[1]])

    assert already_sum.exit_code == 0, already_sum.output
    assert "already summarized" in already_sum.output
    assert "An invented summary." in already_sum.output
    assert already_ref.exit_code == 0, already_ref.output
    assert "refused already" in already_ref.output
    assert "An invented reason." in already_ref.output
    assert provider.requests == []


def test_fetch_while_halted_or_rate_limited_exits_nonzero(
    cli_database: str, provider: Provider
) -> None:
    _seeded(cli_database, 1)

    async def halt_run(database: Database) -> None:
        async with database.session() as session:
            await record_run(
                session,
                started_at=NOW,
                finished_at=NOW,
                outcome=YtSummaryRunOutcome.HALTED,
                videos_due=1,
                videos_summarized=0,
                videos_refused=0,
                requests=1,
                input_tokens=0,
                output_tokens=0,
                error="An invented halt.",
                wait_until=None,
            )

    _seeding(cli_database, halt_run)
    halted = runner.invoke(app, ["yt", "summarize", "--fetch", LINK])

    assert halted.exit_code == 1
    assert "halted" in halted.output
    assert "--resume" in halted.output
    assert provider.requests == []

    runner.invoke(app, ["yt", "summarize", "--resume"])

    async def wait_run(database: Database) -> None:
        async with database.session() as session:
            await record_run(
                session,
                started_at=datetime.now(UTC),
                finished_at=datetime.now(UTC),
                outcome=YtSummaryRunOutcome.RATE_LIMITED,
                videos_due=1,
                videos_summarized=0,
                videos_refused=0,
                requests=1,
                input_tokens=0,
                output_tokens=0,
                error="rate-limited",
                wait_until=datetime.now(UTC) + timedelta(minutes=15),
            )

    _seeding(cli_database, wait_run)
    waited = runner.invoke(app, ["yt", "summarize", "--fetch", LINK])

    assert waited.exit_code == 1
    assert "waiting until" in waited.output
    assert provider.requests == []


def test_fetch_meeting_halt_blocks_future_runs(
    cli_database: str, provider: Provider, ceilings: None
) -> None:
    _seeded(cli_database, 1)
    provider.answers = [refused(401)]

    halted = runner.invoke(app, ["yt", "summarize", "--fetch", LINK])
    later = runner.invoke(app, ["yt", "summarize"])

    assert halted.exit_code == 1
    assert "halted" in halted.output and "--resume" in halted.output
    assert later.exit_code == 0
    assert "halted" in later.output
    assert len(provider.requests) == 1


def test_the_help_names_the_fetch() -> None:
    result = runner.invoke(app, ["yt", "summarize", "--help"])

    said = " ".join(result.output.split())
    assert result.exit_code == 0
    assert "--fetch" in said
    assert "one stored video is summarized now" in said
