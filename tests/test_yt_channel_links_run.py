"""The reader of channel links: one run, on real rows of a `_test`
database and a fake engine.

The engine is never run: a fake stands where ``build_engine`` puts the
real one, behind the seam ``read_page``, answering for each channel what
the test says — a page, or an error as the real seam classifies one.
Every scenario of a run is answered on rows: what it reads, what stops
it, how each stop is recorded, and what its line says.
"""

import logging
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from pydantic import SecretStr
from sqlalchemy import func, select
from yt_channel_links_seed import (
    CONSENT,
    LINKS,
    PAGE_COST,
    FakeEngine,
    Pace,
    gone,
    listing,
    page,
    read_already,
    read_page,
    reading,
    seed_channel,
    seed_telegram,
)
from yt_subtitles_seed import NOW, seed_video
from yt_subtitles_seed import seed_channel as seed_pass_channel
from ytfakes import channel_id

from itgraph.config import ProxyType, settings
from itgraph.db.models import (
    ChannelStatus,
    YtChannelLinkFailure,
    YtQuotaDay,
    YtRawChannelLink,
    YtRequest,
    YtSubtitleRun,
    YtSubtitleRunOutcome,
)
from itgraph.db.session import Database
from itgraph.db.yt_channel_links import due_channels
from itgraph.db.yt_subtitles import record_run, resume
from itgraph.yt import channel_links, subtitles
from itgraph.yt.channel_links import (
    PAGE_BYTES,
    PREFIX,
    LinksSummary,
    run_channel_links,
)
from itgraph.yt.subtitles import BOT_CHECK, BotCheck, Failure, NoRoute, Refusal
from itgraph.yt.subtitles_pass import run_subtitles

DAY = timedelta(days=1)
GIB = 1024**3


@pytest.fixture
def pace() -> Pace:
    return Pace()


@pytest.fixture
def route(monkeypatch: pytest.MonkeyPatch) -> None:
    """A route configured, the gap and the budget at their defaults, and
    the pass's ceilings — the pass runs beside the reader in one test."""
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
def engine(route: None, monkeypatch: pytest.MonkeyPatch) -> FakeEngine:
    fake = FakeEngine()

    def build(logger: Any, spent: subtitles.Spent) -> FakeEngine:
        # The real engine's requests are the run's; the fake's are too.
        fake.spent = spent
        return fake

    monkeypatch.setattr(subtitles, "build_engine", build)
    monkeypatch.setattr(channel_links, "read_page", read_page)
    return fake


async def _run(
    database: Database, pace: Pace, limit: int = 10
) -> LinksSummary:
    return await run_channel_links(
        database, limit=limit, clock=pace.clock, sleep=pace.sleep
    )


async def _seed(database: Database, *numbers: int) -> list[str]:
    for number in numbers:
        await seed_channel(database, number)
    return [channel_id(number) for number in numbers]


async def _runs(database: Database) -> list[YtSubtitleRun]:
    async with database.session() as session:
        return list(await session.scalars(select(YtSubtitleRun)))


async def _due(database: Database) -> int:
    async with database.session() as session:
        due = await due_channels(session, limit=0)
        return due.total


async def _failures(database: Database) -> dict[str, YtChannelLinkFailure]:
    async with database.session() as session:
        return {
            row.channel_id: row
            for row in (
                await session.scalars(select(YtChannelLinkFailure))
            ).all()
        }


async def _count(database: Database, model: type) -> int:
    async with database.session() as session:
        return int(
            await session.scalar(select(func.count()).select_from(model)) or 0
        )


async def _spent_by_the_pass(database: Database, bytes: int) -> None:
    """A run of the pass recorded complete, having transferred ``bytes``."""
    async with database.session() as session:
        await record_run(
            session,
            started_at=NOW - DAY,
            finished_at=NOW - DAY,
            outcome=YtSubtitleRunOutcome.COMPLETE,
            videos_due=1,
            videos_read=1,
            found=1,
            none=0,
            unreadable=0,
            requests=3,
            bytes=bytes,
            error=None,
        )


# --- what a run reads --------------------------------------------------------


async def test_a_run_reads_what_is_due_one_request_a_channel(
    database: Database, engine: FakeEngine, pace: Pace
) -> None:
    """Each channel one request, the gap between two, and each reading
    what its page listed. The line counts what the pages named and names
    no channel, no title and no link."""
    due = await _seed(database, 1, 2, 3)
    engine.pages[due[0]] = page(1)

    summary = await _run(database, pace, limit=3)

    assert engine.asked == due
    assert pace.slept == [3.0, 3.0]
    first = await reading(database, due[0])
    second = await reading(database, due[1])
    assert first is not None and first.links == LINKS
    assert first.bytes == PAGE_COST and first.fetched_at == NOW
    assert second is not None and second.links == []
    assert summary.line() == (
        "due 3, read 3, linked 1, telegram 1, known 0, new 0, "
        "unknown 1, invites 1, shelved 0, requests 3, bytes 5700, complete"
    )
    # A run that ends well leaves no row among the pass's.
    assert await _runs(database) == []


async def test_no_key_is_read_and_no_unit_is_booked(
    database: Database, engine: FakeEngine, pace: Pace
) -> None:
    """No YouTube key is configured here, and nothing of the Data API is
    asked: neither pool moves."""
    await _seed(database, 1)

    await _run(database, pace)

    assert await _count(database, YtQuotaDay) == 0
    assert await _count(database, YtRequest) == 0


async def test_a_run_is_bounded_by_its_limit(
    database: Database, engine: FakeEngine, pace: Pace
) -> None:
    due = await _seed(database, 1, 2, 3, 4, 5)

    summary = await _run(database, pace, limit=3)

    assert (summary.due, summary.read) == (5, 3)
    assert engine.asked == due[:3]
    assert await _due(database) == 2


async def test_the_seeds_are_read_first_by_id(
    database: Database, engine: FakeEngine, pace: Pace
) -> None:
    for number in (9, 3):
        await seed_channel(database, number)
    for number in (1, 5, 7):
        await seed_channel(database, number, status=ChannelStatus.CANDIDATE)

    summary = await _run(database, pace, limit=2)

    assert summary.due == 5
    assert engine.asked == [channel_id(3), channel_id(9)]


async def test_a_channel_read_is_not_read_again(
    database: Database, engine: FakeEngine, pace: Pace
) -> None:
    due = await _seed(database, 1, 2, 3)
    await _run(database, pace, limit=2)

    summary = await _run(database, pace, limit=2)

    assert engine.asked == due
    assert (summary.due, summary.read) == (1, 1)


async def test_the_counts_tell_a_link_only_the_page_lists(
    database: Database, engine: FakeEngine, pace: Pace
) -> None:
    """Three channels: one whose page names a Telegram channel its own
    description names too, one whose page names one the description does
    not, and one whose page names a username the inventory does not
    hold."""
    await seed_telegram(database, 101, username="fake_notes")
    await seed_telegram(database, 102, username="fake_podcast")
    described = await seed_channel(
        database, 1, description="Fake text; our Telegram is t.me/fake_notes"
    )
    silent = await seed_channel(
        database, 2, description="Fake text with no link at all"
    )
    outside = await seed_channel(database, 3)
    engine.pages[described] = listing(described, "t.me/fake_notes")
    engine.pages[silent] = listing(silent, "t.me/fake_podcast")
    engine.pages[outside] = listing(outside, "t.me/fake_nobody")

    summary = await _run(database, pace)

    assert summary.line() == (
        "due 3, read 3, linked 3, telegram 3, known 2, new 1, "
        "unknown 1, invites 0, shelved 0, requests 3, bytes 5700, complete"
    )


# --- refusals ----------------------------------------------------------------


async def test_a_channel_that_is_gone_is_recorded_and_never_asked_again(
    database: Database, engine: FakeEngine, pace: Pace
) -> None:
    """YouTube answers a channel that is gone with a page of its own; the
    reading keeps its reason, and the run reads on."""
    due = await _seed(database, 1, 2, 3)
    engine.pages[due[0]] = gone()

    summary = await _run(database, pace, limit=3)

    assert engine.asked == due
    assert summary.read == 3 and summary.linked == 0
    first = await reading(database, due[0])
    assert first is not None
    assert first.links is None
    assert first.refused == "This fake channel does not exist."
    assert first.bytes == PAGE_COST
    assert await _due(database) == 0
    # YouTube's answer, not the reader's own not reading.
    assert await _failures(database) == {}


async def test_a_404_the_engine_raises_is_recorded_with_its_reason(
    database: Database, engine: FakeEngine, pace: Pace
) -> None:
    due = await _seed(database, 1)
    engine.pages[due[0]] = Refusal("YouTube answered 404")

    summary = await _run(database, pace)

    assert summary.outcome is YtSubtitleRunOutcome.COMPLETE
    first = await reading(database, due[0])
    assert first is not None and first.refused == "YouTube answered 404"


async def test_two_refused_then_a_good_one_and_the_run_carries_on(
    database: Database, engine: FakeEngine, pace: Pace
) -> None:
    due = await _seed(database, 1, 2, 3)
    engine.pages[due[0]] = gone()
    engine.pages[due[1]] = Refusal("YouTube answered 404")

    summary = await _run(database, pace)

    assert engine.asked == due
    assert summary.outcome is YtSubtitleRunOutcome.COMPLETE
    assert await _runs(database) == []


async def test_three_refused_in_a_row_halt_collection_until_resumed(
    database: Database,
    engine: FakeEngine,
    pace: Pace,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The run ends halted, naming the three; each stays recorded; no
    later run of the reader or of the pass makes a request until
    ``itgraph yt subtitles --resume``; then the reader reads."""
    due = await _seed(database, 1, 2, 3, 4)
    for channel in due[:3]:
        engine.pages[channel] = gone()

    summary = await _run(database, pace, limit=4)

    assert engine.asked == due[:3]
    assert summary.outcome is YtSubtitleRunOutcome.HALTED
    assert summary.error is not None
    assert summary.error.startswith(PREFIX)
    assert all(channel in summary.error for channel in due[:3])
    for channel in due[:3]:
        row = await reading(database, channel)
        assert row is not None and row.refused is not None
    # One row, among the pass's: the halt, with no videos and with the
    # bytes its readings do not hold.
    [run] = await _runs(database)
    assert run.outcome is YtSubtitleRunOutcome.HALTED
    assert (run.videos_due, run.videos_read) == (0, 0)
    assert run.error == summary.error
    assert run.bytes == 0

    # The reader, while the halt is open: no request, nothing recorded.
    halted = await _run(database, pace, limit=4)
    assert engine.asked == due[:3]
    assert halted.outcome is YtSubtitleRunOutcome.HALTED
    assert halted.error is not None and halted.error.startswith(PREFIX)
    assert len(await _runs(database)) == 1

    # The pass, while the halt is open: a video of its own is due.
    await seed_pass_channel(database, number=9)
    await read_already(database, channel_id(9))
    await seed_video(
        database, 1, published=datetime.now(UTC) - 10 * DAY, channel=9
    )

    def never(*args: Any, **kwargs: Any) -> None:
        raise AssertionError("the pass asked YouTube for a video")

    monkeypatch.setattr(subtitles, "extract", never)
    passed = await run_subtitles(database)
    assert passed.outcome is YtSubtitleRunOutcome.HALTED
    assert engine.asked == due[:3]

    # Resumed: the reader reads what is left.
    async with database.session() as session:
        await resume(session, at=NOW)
    resumed = await _run(database, pace, limit=4)
    assert engine.asked == due
    assert resumed.read == 1
    assert resumed.outcome is YtSubtitleRunOutcome.COMPLETE
    # The pass ran over this database too, and counted nothing here.
    assert await _failures(database) == {}


# --- a halt ------------------------------------------------------------------


async def test_the_third_channel_s_bot_check_halts_collection(
    database: Database, engine: FakeEngine, pace: Pace
) -> None:
    """The run ends at once; the first two keep their readings and the
    third is still due; the halt is recorded among the pass's runs, with
    the bytes its readings do not hold. The seam raises what ``read_page``
    classifies a bot check as, whether YouTube answered it by a page or
    by a status."""
    due = await _seed(database, 1, 2, 3)
    engine.pages[due[0]] = page(1)
    engine.pages[due[2]] = BotCheck(BOT_CHECK)

    summary = await _run(database, pace)

    assert engine.asked == due
    assert summary.outcome is YtSubtitleRunOutcome.HALTED
    assert summary.error is not None and BOT_CHECK in summary.error
    assert due[2] in summary.error
    assert await reading(database, due[0]) is not None
    assert await reading(database, due[2]) is None
    assert await _due(database) == 1
    [run] = await _runs(database)
    assert run.outcome is YtSubtitleRunOutcome.HALTED
    assert run.error == summary.error
    assert run.bytes == PAGE_COST


@pytest.mark.parametrize(
    "answer",
    [
        pytest.param(BotCheck("YouTube answered 429"), id="a 429"),
        pytest.param(BotCheck("YouTube answered 403"), id="a 403"),
    ],
)
async def test_a_429_or_a_403_from_the_engine_halts_too(
    database: Database, engine: FakeEngine, pace: Pace, answer: BotCheck
) -> None:
    due = await _seed(database, 1)
    engine.pages[due[0]] = answer

    summary = await _run(database, pace)

    assert summary.outcome is YtSubtitleRunOutcome.HALTED
    assert await reading(database, due[0]) is None
    assert len(await _runs(database)) == 1
    assert await _failures(database) == {}


async def test_a_halt_the_pass_met_keeps_the_reader_from_the_site(
    database: Database, engine: FakeEngine, pace: Pace
) -> None:
    await _seed(database, 1)
    async with database.session() as session:
        await record_run(
            session,
            started_at=NOW - DAY,
            finished_at=NOW - DAY,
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

    summary = await _run(database, pace)

    assert engine.asked == []
    assert summary.outcome is YtSubtitleRunOutcome.HALTED
    assert summary.error is not None and "halted since" in summary.error
    assert len(await _runs(database)) == 1


# --- a failure ---------------------------------------------------------------


@pytest.mark.parametrize(
    "answer",
    [
        pytest.param(page(2), id="another channel's page"),
        pytest.param(CONSENT, id="the consent wall"),
        pytest.param(Failure("Cannot connect to proxy"), id="the route down"),
        pytest.param(
            Failure("the page's data cannot be read"), id="unreadable data"
        ),
    ],
)
async def test_a_failure_ends_the_run_and_leaves_the_channel_due(
    database: Database, engine: FakeEngine, pace: Pace, answer: Any
) -> None:
    due = await _seed(database, 1, 2)
    engine.pages[due[0]] = answer

    summary = await _run(database, pace)

    assert engine.asked == due[:1]
    assert summary.outcome is YtSubtitleRunOutcome.FAILED
    assert summary.error is not None and due[0] in summary.error
    assert "Fake" not in summary.error and "t.me" not in summary.error
    assert await reading(database, due[0]) is None
    assert await _due(database) == 2
    assert await _runs(database) == []
    assert engine.closed


async def test_a_page_past_the_ceiling_is_not_read_as_the_channel_s(
    database: Database, engine: FakeEngine, pace: Pace
) -> None:
    due = await _seed(database, 1)
    engine.cost = PAGE_BYTES + 1
    engine.pages[due[0]] = page(1)

    summary = await _run(database, pace)

    assert summary.outcome is YtSubtitleRunOutcome.FAILED
    assert summary.error is not None and "past 16 MiB" in summary.error
    assert await reading(database, due[0]) is None


async def test_a_failure_is_counted_for_its_channel_alone(
    database: Database, engine: FakeEngine, pace: Pace
) -> None:
    """One row for the channel the run ended on, saying how many runs and
    what the last one said; every other channel is due as before, and the
    run's line counts it shelved not."""
    due = await _seed(database, 1, 2)
    engine.pages[due[0]] = Failure("Cannot connect to proxy")

    summary = await _run(database, pace)

    assert summary.outcome is YtSubtitleRunOutcome.FAILED
    assert "shelved 0," in summary.line()
    [failure] = (await _failures(database)).values()
    assert failure.channel_id == due[0]
    assert failure.attempts == 1
    assert failure.last_attempt_at == NOW
    assert failure.last_error == "Cannot connect to proxy"
    assert await _due(database) == 2


async def test_the_third_failure_shelves_the_channel(
    database: Database, engine: FakeEngine, pace: Pace
) -> None:
    """Three runs end failed on one channel's page: each leaves it due,
    and the third shelves it. The fourth reads past it to the next
    channel, and both lines count one shelved. Nothing of the channel is
    in the readings."""
    due = await _seed(database, 1, 2)
    engine.pages[due[0]] = page(2)
    lines = []

    for attempt in range(3):
        summary = await _run(database, pace)
        assert summary.outcome is YtSubtitleRunOutcome.FAILED
        assert summary.error is not None and due[0] in summary.error
        assert summary.due == 2 and summary.read == 0
        lines.append(summary.line())
    assert all(line.startswith("due 2, read 0,") for line in lines)
    assert "shelved 0," in lines[1]
    assert "shelved 1," in lines[2]
    assert await reading(database, due[0]) is None
    assert await _due(database) == 1

    fourth = await _run(database, pace)

    assert engine.asked == [due[0]] * 3 + [due[1]]
    assert (fourth.due, fourth.read) == (1, 1)
    assert "shelved 1," in fourth.line()
    assert fourth.outcome is YtSubtitleRunOutcome.COMPLETE
    assert await reading(database, due[1]) is not None
    [failure] = (await _failures(database)).values()
    assert (failure.channel_id, failure.attempts) == (due[0], 3)
    assert failure.last_error == "the page is not the channel's"


# --- the budget and the route ------------------------------------------------


async def test_the_month_s_budget_spent_by_both_readers_leaves_the_rest_due(
    database: Database,
    engine: FakeEngine,
    pace: Pace,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A gibibyte: a run of the pass spent all but a hundred bytes of it,
    and a reading of the reader the rest."""
    await _seed(database, 1, 2)
    held = await seed_channel(database, 9)
    await read_already(database, held)
    monkeypatch.setattr(settings, "youtube_subtitles_monthly_gigabytes", 1)
    await _spent_by_the_pass(database, GIB - 100)
    async with database.session() as session:
        row = await session.get(YtRawChannelLink, held)
        assert row is not None
        row.bytes = 100

    summary = await _run(database, pace)

    assert engine.asked == []
    assert summary.line().endswith("complete; the month's budget is spent")
    assert await _due(database) == 2


async def test_the_budget_is_checked_before_each_page(
    database: Database,
    engine: FakeEngine,
    pace: Pace,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """With a hundred bytes left the first page is asked for — what a page
    costs is not known before it comes — and the second is not."""
    due = await _seed(database, 1, 2)
    monkeypatch.setattr(settings, "youtube_subtitles_monthly_gigabytes", 1)
    await _spent_by_the_pass(database, GIB - 100)

    summary = await _run(database, pace)

    assert engine.asked == due[:1]
    assert summary.read == 1
    assert summary.line().endswith("complete; the month's budget is spent")


async def test_without_a_route_nothing_is_asked_and_nothing_recorded(
    database: Database, pace: Pace, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _seed(database, 1)
    monkeypatch.setattr(settings, "proxy_host", None)

    with pytest.raises(NoRoute):
        await run_channel_links(
            database, limit=3, clock=pace.clock, sleep=pace.sleep
        )

    assert await _runs(database) == []
    assert await _count(database, YtRawChannelLink) == 0


# --- the logs ----------------------------------------------------------------


async def test_logs_carry_ids_and_counts_alone(
    database: Database,
    engine: FakeEngine,
    pace: Pace,
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """With logging at debug level over pages of titles and links, and a
    route that fails naming the proxy as it was given: no record carries
    a title, a link or the proxy's password."""
    due = await _seed(database, 1, 2)
    monkeypatch.setattr(settings, "proxy_password", SecretStr("fake-password"))
    engine.pages[due[0]] = page(1)
    engine.pages[due[1]] = Failure(
        "Cannot connect to proxy socks5://user:fake-password@proxy.invalid:1080"
    )

    with caplog.at_level(logging.DEBUG):
        await _run(database, pace)

    assert due[0] in caplog.text
    assert "[password]" in caplog.text
    assert "fake-password" not in caplog.text
    assert "Fake Notes (Telegram)" not in caplog.text
    assert "telegram.me/fake_nobody" not in caplog.text
