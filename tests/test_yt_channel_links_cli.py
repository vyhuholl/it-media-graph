"""`itgraph yt channel-links`: a run by hand, and the print.

Against the throwaway database, with the engine faked behind its seam:
printing, the command reaches nothing beyond the database; a run reaches
the fake alone. Sync tests, as the other CLI tests are — the command runs
its own event loop.
"""

import asyncio
from typing import Any

import pytest
from typer.testing import CliRunner
from yt_channel_links_seed import (
    CONSENT,
    LINKS,
    NOW,
    FakeEngine,
    page,
    read_page,
    seed_channel,
)
from ytfakes import channel_id

from itgraph.cli import _when, app
from itgraph.config import ProxyType, settings
from itgraph.db.session import Database
from itgraph.db.yt_channel_links import (
    count_failure,
    store_links,
    store_refusal,
)
from itgraph.yt import channel_links, subtitles
from itgraph.yt.subtitles import BOT_CHECK, BotCheck

runner = CliRunner()

CHANNEL = channel_id(1)
REFUSED = "This fake channel does not exist."


@pytest.fixture
def engine(monkeypatch: pytest.MonkeyPatch, cli_database: str) -> FakeEngine:
    """The reader's seam behind a fake; and a route, so a command runs."""
    fake = FakeEngine()

    def build(logger: Any, spent: subtitles.Spent) -> FakeEngine:
        # The real engine's requests are the run's; the fake's are too.
        fake.spent = spent
        return fake

    monkeypatch.setattr(subtitles, "build_engine", build)
    monkeypatch.setattr(channel_links, "read_page", read_page)
    for name, value in (
        ("youtube_subtitles_gap_seconds", 3.0),
        ("youtube_subtitles_monthly_gigabytes", 250),
        ("proxy_type", ProxyType.SOCKS5),
        ("proxy_host", "proxy.invalid"),
        ("proxy_port", 1080),
    ):
        monkeypatch.setattr(settings, name, value)
    return fake


def _seeded(
    url: str, *numbers: int, stored: dict[str, Any] | None = None
) -> None:
    """The channels of the numbers given, and a reading for each entry of
    ``stored`` — a channel id to ``{"links": …}`` or ``{"refused": …}``."""

    async def run() -> None:
        database = Database(url)
        try:
            for number in numbers:
                await seed_channel(database, number)
            for channel, reading in (stored or {}).items():
                async with database.session() as session:
                    if "refused" in reading:
                        await store_refusal(
                            session,
                            channel_id=channel,
                            reason=reading["refused"],
                            bytes=0,
                            at=NOW,
                        )
                    else:
                        await store_links(
                            session,
                            channel_id=channel,
                            links=reading["links"],
                            bytes=0,
                            at=NOW,
                        )
        finally:
            await database.dispose()

    asyncio.run(run())


# --- printing ----------------------------------------------------------------


def test_stored_links_are_printed_each_with_its_title_and_its_address(
    cli_database: str,
) -> None:
    """With no route configured: printing reaches nothing beyond the
    database."""
    _seeded(cli_database, 1, stored={CHANNEL: {"links": LINKS[:2]}})

    result = runner.invoke(app, ["yt", "channel-links", CHANNEL])

    assert result.exit_code == 0
    assert result.output.splitlines() == [
        f"{CHANNEL} - Fake Notes (Telegram): t.me/fake_notes",
        f"{CHANNEL} - Fake Chat (Telegram): t.me/+fakeinvite00000000aa",
    ]


def test_a_refused_page_says_so_with_youtube_s_reason(
    cli_database: str,
) -> None:
    _seeded(cli_database, 1, stored={CHANNEL: {"refused": REFUSED}})

    result = runner.invoke(app, ["yt", "channel-links", CHANNEL])

    assert result.exit_code == 0
    assert result.output.strip() == (
        f"{CHANNEL}: YouTube would not serve the page: {REFUSED} "
        f"(read {_when(NOW)})"
    )


def test_a_channel_whose_page_lists_none_says_so(cli_database: str) -> None:
    _seeded(cli_database, 1, stored={CHANNEL: {"links": []}})

    result = runner.invoke(app, ["yt", "channel-links", CHANNEL])

    assert result.output.strip() == (
        f"{CHANNEL}: this channel lists no links (read {_when(NOW)})"
    )


def test_nothing_read_yet_says_so(cli_database: str) -> None:
    _seeded(cli_database, 1)

    result = runner.invoke(app, ["yt", "channel-links", CHANNEL])

    assert (
        result.output.strip()
        == f"{CHANNEL}: no links of this channel have been read"
    )


def test_a_channel_nobody_stored_says_so(cli_database: str) -> None:
    result = runner.invoke(app, ["yt", "channel-links", CHANNEL])

    assert result.output.strip() == f"{CHANNEL}: no such channel is stored"


def test_a_shelved_channel_says_after_how_many_runs_and_what(
    cli_database: str,
) -> None:
    """Three runs ended failed on its page: the print says after how many,
    and what the last one said, and reaches nothing beyond the database."""

    async def shelve() -> None:
        database = Database(cli_database)
        try:
            for attempt in range(3):
                async with database.session() as session:
                    await count_failure(
                        session,
                        channel_id=CHANNEL,
                        error=f"fake failure {attempt}",
                        at=NOW,
                    )
        finally:
            await database.dispose()

    _seeded(cli_database, 1)
    asyncio.run(shelve())

    result = runner.invoke(app, ["yt", "channel-links", CHANNEL])

    assert result.exit_code == 0
    assert result.output.strip() == (
        f"{CHANNEL}: shelved after 3 failed runs, the last on {_when(NOW)} "
        "saying: fake failure 2. No run asks for it again while its row is "
        "in yt_channel_link_failures."
    )


# --- the flags ---------------------------------------------------------------


def test_the_flags_refuse_what_they_cannot_go_with(
    cli_database: str, engine: FakeEngine
) -> None:
    """A run states its bound: with neither a channel nor a limit the
    command refuses before any request, and a limit is no print's."""
    _seeded(cli_database, 1)
    bare = runner.invoke(app, ["yt", "channel-links"])
    printing = runner.invoke(
        app, ["yt", "channel-links", "--limit", "2", CHANNEL]
    )

    assert bare.exit_code != 0
    assert (
        "name a channel to print its links, or --limit for a run"
        in bare.output
    )
    assert printing.exit_code != 0
    assert "--limit is for a run, not for printing" in printing.output
    assert engine.asked == []


# --- a run by the command ----------------------------------------------------


def test_the_command_reads_under_a_limit_and_prints_its_line(
    cli_database: str, engine: FakeEngine
) -> None:
    _seeded(cli_database, 1, 2, 3)
    engine.pages[CHANNEL] = page(1)

    result = runner.invoke(app, ["yt", "channel-links", "--limit", "1"])

    assert result.exit_code == 0
    assert result.output.strip() == (
        "due 3, read 1, linked 1, telegram 1, known 0, new 0, "
        "unknown 1, invites 1, shelved 0, requests 1, bytes 1900, complete"
    )
    assert engine.asked == [CHANNEL]


def test_a_halted_run_says_how_to_resume_and_exits_non_zero(
    cli_database: str, engine: FakeEngine
) -> None:
    """Run by hand, a run that stopped is a command that failed: whoever
    ran it reads why at once."""
    _seeded(cli_database, 1)
    engine.pages[CHANNEL] = BotCheck(BOT_CHECK)

    result = runner.invoke(app, ["yt", "channel-links", "--limit", "1"])

    assert result.exit_code == 1
    assert "halted: channel links: " in result.output
    assert "`itgraph yt subtitles --resume` is run" in result.output


def test_a_failed_run_says_why_and_exits_non_zero(
    cli_database: str, engine: FakeEngine
) -> None:
    _seeded(cli_database, 1)
    engine.pages[CHANNEL] = CONSENT

    result = runner.invoke(app, ["yt", "channel-links", "--limit", "1"])

    assert result.exit_code == 1
    assert result.output.splitlines() == [
        (
            "due 1, read 0, linked 0, telegram 0, known 0, new 0, unknown 0, "
            "invites 0, shelved 0, requests 1, bytes 1900, failed"
        ),
        f"failed: {CHANNEL}: the page carries no initial data",
    ]


def test_with_no_route_the_command_refuses_before_any_request(
    cli_database: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The real ``build_engine``: no proxy, no request, a sentence, exit 1."""
    _seeded(cli_database, 1)
    monkeypatch.setattr(settings, "proxy_host", None)

    result = runner.invoke(app, ["yt", "channel-links", "--limit", "1"])

    assert result.exit_code == 1
    assert (
        "no proxy is configured for the subtitles (PROXY_HOST and PROXY_PORT)"
        in (result.output)
    )
    assert "due" not in result.output
