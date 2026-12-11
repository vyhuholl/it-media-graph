"""What `itgraph affiliates` and `itgraph family` add by being one command
over both platforms.

Each platform's own behaviour — a report's ranking, a confirmation's
effect, a token's rejection, a withdrawal — stays asserted in
``test_tg_cli.py`` and ``test_yt_affiliation_cli.py``, through the merged
names, and the seeds come from there. What is asserted here is what
neither platform's command could do alone: a source, what an option
reaches, a name both inventories hold, a statement of two platforms, and
one bulk rejection over both.
"""

import asyncio
import re
from datetime import UTC, datetime
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from test_affiliation_run import seed_named
from test_cross_offer_families import (
    a_pair_naming_a_channel_the_inventory_does_not_hold,
)
from test_tg_cli import (
    KNOWN,
    seed_seed_channel,
)
from test_tg_cli import (
    seed_handle_group_fixture as seed_handle_group,
)
from test_yt_affiliation_cli import A, B, scalar, seed_titled
from test_yt_affiliation_cli import (
    seed_affiliation_fixture as seed_youtube_group,
)
from tglinks import tg_posts
from typer.testing import CliRunner
from xplat import CANDIDATE as OUT_OF_SCOPE
from xplat import (
    OUTSIDE,
    SEED,
    X1,
    X2,
    X3,
    a_payload,
    a_video,
    discussion_chat,
    linking_posts,
    proposed,
    store,
    telegram,
    youtube,
)
from xplat import A as NOTES_TG
from xplat import B as POD_TG
from xplat import C as QUIET_TG
from ytfakes import channel_id, channel_resource

from itgraph.affiliation.signals import (
    DEFAULT_THRESHOLDS as CROSS_DEFAULT_THRESHOLDS,
)
from itgraph.affiliation.signals import (
    DEFAULT_WEIGHTS as CROSS_DEFAULT_WEIGHTS,
)
from itgraph.cli import app
from itgraph.db.models import DescriptionDirection, LinkPlace, RawChannel
from itgraph.db.session import Database
from itgraph.db.yt_channels import create_channels, store_payloads
from itgraph.tg.affiliation.signals import DEFAULT_THRESHOLDS, DEFAULT_WEIGHTS
from itgraph.yt.affiliation.signals import (
    DEFAULT_THRESHOLDS as YT_DEFAULT_THRESHOLDS,
)
from itgraph.yt.affiliation.signals import (
    DEFAULT_WEIGHTS as YT_DEFAULT_WEIGHTS,
)

runner = CliRunner()

# Second handle groups on Telegram, and their first channel id.
NOTES = KNOWN + 20
MUPPET = KNOWN + 30
# Channels out of scope, a pair on each platform.
HIDDEN_TELEGRAM = (KNOWN + 40, KNOWN + 41)
HIDDEN_YOUTUBE = (channel_id(51), channel_id(52))
# The discussion chat of the Telegram channel every signal proposes.
CHAT = NOTES_TG + 10


def both_awaiting_review(url: str) -> None:
    """Three pairs awaiting review on each platform, none named alike."""
    seed_handle_group(url)
    seed_youtube_group(url)


def seed_hidden_telegram_pair(url: str) -> None:
    """Two channels out of scope whose titles share two tokens.

    Computed and stored like any pair, and hidden from the review list
    for want of a seed on either side.
    """

    async def build() -> None:
        engine = create_async_engine(url)
        try:
            async with (
                async_sessionmaker(engine)() as session,
                session.begin(),
            ):
                await session.execute(
                    text(
                        "INSERT INTO tg_channels "
                        "(tg_id, username, title, discovered_via, status) "
                        "VALUES "
                        "(:a, 'covert_show', 'Covert Alpha Show', 'manual', "
                        "'candidate'), "
                        "(:b, 'covert_podcast', 'Covert Alpha Podcast', "
                        "'manual', 'candidate')"
                    ),
                    {"a": HIDDEN_TELEGRAM[0], "b": HIDDEN_TELEGRAM[1]},
                )
        finally:
            await engine.dispose()

    asyncio.run(build())


def seed_hidden_youtube_pair(url: str) -> None:
    """Two channels no review has accepted, whose titles share two tokens:
    the same pair, computed and stored, and hidden the same way."""

    async def build() -> None:
        database = Database(url)
        try:
            async with database.session() as session:
                await create_channels(session, HIDDEN_YOUTUBE)
                await store_payloads(
                    session,
                    {
                        HIDDEN_YOUTUBE[0]: channel_resource(
                            51, handle="covertshow", title="Covert Alpha Show"
                        ),
                        HIDDEN_YOUTUBE[1]: channel_resource(
                            52,
                            handle="covertpodcast",
                            title="Covert Alpha Podcast",
                        ),
                    },
                    fetched_at=datetime.now(UTC),
                )
        finally:
            await database.dispose()

    asyncio.run(build())


def pairs_across(url: str) -> None:
    """Three pairs across the platforms awaiting review: a Telegram channel
    and a YouTube one that share a handle, three times."""
    asyncio.run(seed_named(Database(url)))


def youtubes_own_pair(url: str) -> None:
    """Two seeds whose handles share ``wombat``, two thirds of each: a
    pair YouTube's own rule proposes."""
    seed_titled(
        url, (81, "wombat_one", "Wombat One"), (82, "wombat_two", "Wombat Two")
    )


def every_list_awaiting_review(url: str) -> None:
    """Shown pending pairs on every list, and a hidden pair on each.

    YouTube's own pair is on other channels than the pairs across the
    platforms, so neither seed overwrites the other. YouTube's list holds
    a second shown pair besides its own: the titles of the pairs across
    the platforms share ``video`` under YouTube's rule too.
    """
    seed_handle_group(url)
    youtubes_own_pair(url)
    asyncio.run(seed_named(Database(url), second=OUT_OF_SCOPE))
    seed_hidden_telegram_pair(url)
    seed_hidden_youtube_pair(url)
    runner.invoke(app, ["affiliates"])


async def every_signal_on_one_pair(database: Database) -> None:
    """A Telegram channel and a YouTube one that each of the six signals
    proposes: the channel's description links the YouTube one and that
    one's links back; they share a handle, a title and a token; ten of the
    channel's own posts link the YouTube one, on ten days; and eight of
    its videos link the channel back, three of them through the channel's
    discussion chat."""
    await telegram(database, (NOTES_TG, "fake_notes", "Fake Notes", SEED))
    await discussion_chat(
        database, parent=NOTES_TG, tg_id=CHAT, username="fake_notes_chat"
    )
    await youtube(
        database,
        (X1, SEED),
        payloads={
            X1: a_payload(
                1,
                handle="fake_notes",
                title="Fake Notes",
                description="Пишите: t.me/fake_notes",
            )
        },
    )
    await tg_posts(database, NOTES_TG, *linking_posts(10, "fake_notes"))
    async with database.session() as session:
        session.add(
            RawChannel(
                channel_id=NOTES_TG,
                payload={
                    "full_chat": {
                        "about": (
                            "Мы на YouTube: "
                            "https://www.youtube.com/@fake_notes"
                        )
                    }
                },
                fetched_at=datetime.now(UTC),
            )
        )
        session.add_all(
            [
                *(
                    a_video(number, X1, description="Чат: t.me/fake_notes")
                    for number in range(1, 6)
                ),
                *(
                    a_video(
                        number, X1, description="Пишите: t.me/fake_notes_chat"
                    )
                    for number in range(6, 9)
                ),
            ]
        )


def last_run(url: str, table: str, column: str) -> Any:
    """What the latest run on a platform recorded of one parameter."""
    return scalar(
        url, f"SELECT {column} FROM {table} ORDER BY id DESC LIMIT 1"
    )


def decided(url: str, platform: str, decision: str) -> int:
    """How many of a platform's pairs carry a decision."""
    return scalar(
        url,
        f"SELECT count(*) FROM {platform}_affiliation_candidates "
        f"WHERE decision = '{decision}'",
    )


def decided_across(url: str, decision: str) -> int:
    """How many of the pairs across the platforms carry a decision."""
    return scalar(
        url,
        "SELECT count(*) FROM affiliation_candidates "
        f"WHERE decision = '{decision}'",
    )


def decision_on(url: str, table: str, pair: tuple[Any, Any]) -> Any:
    """The decision recorded on one pair of a platform, by its table."""
    first, second = pair
    return scalar(
        url,
        f"SELECT decision FROM {table} "
        f"WHERE channel_a IN ('{first}', '{second}') "
        f"AND channel_b IN ('{first}', '{second}')",
    )


def decision_across_on(url: str, pair: tuple[int, str]) -> Any:
    """The decision recorded on one pair across the platforms."""
    telegram, youtube = pair
    return scalar(
        url,
        "SELECT decision FROM affiliation_candidates "
        f"WHERE tg_channel_id = {telegram} AND yt_channel_id = '{youtube}'",
    )


def family_of(url: str, channel: str) -> Any:
    """The family a channel keyed `tg:<id>` or `yt:<id>` belongs to, over
    both platforms; none where it is in no family."""
    platform, _, identifier = channel.partition(":")
    return scalar(
        url,
        "SELECT family_key FROM channel_families "
        f"WHERE platform = '{platform}' AND channel_id = '{identifier}'",
    )


def flat(screen: str) -> str:
    """A screen as one line of single spaces: a box wraps its text and
    draws a border through it."""
    return " ".join(screen.replace("│", " ").split())


def pair_rows(report: str) -> list[str]:
    """The pairs a report shows, each as the score it was shown with."""
    return re.findall(r"^\s*(\d\.\d{3})\s", report, flags=re.MULTILINE)


def printed_line(output: str, platform: str) -> list[str]:
    """The confirmation a report printed, as the arguments that run it —
    backslashes and all gone."""
    lines = [line.strip() for line in output.splitlines()]
    start = next(
        index
        for index, line in enumerate(lines)
        if line.startswith(f"itgraph family {platform}:")
    )
    words: list[str] = []
    for line in lines[start:]:
        if not line.startswith(("itgraph family", f"{platform}:")):
            break
        words.extend(word for word in line.split() if word != "\\")
    return words[1:]


def option_helps(help_text: str) -> dict[str, str]:
    """What `--help` says of each option, by its flag."""
    options = flat(help_text).split("Options", 1)[1]
    helps = {}
    for chunk in re.split(r" (?=--[a-z-]+ )", options):
        flag, _, rest = chunk.partition(" ")
        rest = re.sub(r"^(<[^>]+> |\[[^\]]+\] )+", "", rest)
        if flag.startswith("--"):
            helps[flag] = rest.strip(" ╰")
    return helps


# --- the report ---------------------------------------------------------


@pytest.mark.parametrize(
    ("source", "own", "others", "coverage"),
    [
        ("yt", "@acmemain", "@tg_gonzo", "payloads: 5 of 5 channels have one"),
        (
            "tg",
            "@tg_gonzo",
            "@acmemain",
            "descriptions: 1 of 3 channels have one",
        ),
    ],
)
def test_a_source_prints_its_platforms_report_alone(
    cli_database: str,
    source: str,
    own: str,
    others: str,
    coverage: str,
) -> None:
    """'One platform's report': the coverage, the summary line and the
    review list of the platform asked for, and nothing of the other's."""
    both_awaiting_review(cli_database)

    result = runner.invoke(app, ["affiliates", "--source", source])

    assert result.exit_code == 0, result.output
    assert coverage in result.output
    assert result.output.count("candidate pairs proposed") == 1
    assert own in result.output
    assert others not in result.output


def test_with_no_source_it_prints_telegrams_report_then_youtubes(
    cli_database: str,
) -> None:
    """'Both platforms': two reports, Telegram first, each whole."""
    both_awaiting_review(cli_database)

    result = runner.invoke(app, ["affiliates"])

    assert result.exit_code == 0, result.output
    lines = result.output.splitlines()
    telegram = next(i for i, line in enumerate(lines) if "@tg_gonzo" in line)
    youtube = next(i for i, line in enumerate(lines) if "@acmemain" in line)
    assert telegram < youtube
    assert result.output.count("candidate pairs proposed") == 2
    assert result.output.count("payloads: ") == 1
    assert "itgraph family tg:@tg_gonzo tg:@logs_gonzo tg:@files_gonzo" in (
        result.output
    )
    assert "itgraph family yt:@acmemain yt:@acmeblog yt:@acmeextra" in (
        result.output
    )


def test_a_platforms_parameter_reaches_its_report_under_its_source(
    cli_database: str,
) -> None:
    """'A parameter by its name': the run records what it computed under."""
    seed_handle_group(cli_database)

    result = runner.invoke(
        app, ["affiliates", "--source", "tg", "--min-out-edges", "500"]
    )

    assert result.exit_code == 0, result.output
    assert (
        last_run(cli_database, "tg_affiliation_runs", "min_out_edges") == 500
    )


def test_a_limit_bounds_each_platforms_list(cli_database: str) -> None:
    """'A bound on the list': six pairs awaiting review on each platform,
    five shown on each, and the highest-scoring ones."""
    seed_handle_group(cli_database)
    seed_handle_group(cli_database, "muppet", MUPPET, ("diary", "letters"))
    seed_youtube_group(cli_database)
    seed_titled(
        cli_database,
        (61, "kindred_one", "Kindred One"),
        (62, "kindred_two", "Kindred Two"),
        (63, "kindred_six", "Kindred Six"),
    )

    result = runner.invoke(app, ["affiliates", "--limit", "5"])

    assert result.exit_code == 0, result.output
    # Each report still says what it computed: the bound is on the list.
    assert result.output.count("6 candidate pairs proposed") == 2
    telegram, _, youtube = result.output.partition("payloads: ")
    assert len(pair_rows(telegram)) == 5
    assert pair_rows(youtube) == ["1.500", "1.000", "1.000", "0.420", "0.420"]
    # Two of the three lowest-scoring pairs: the third is the one not shown.
    assert sum("@kindred_" in line for line in youtube.splitlines()) == 2


@pytest.mark.parametrize("command", ["affiliates", "family"])
@pytest.mark.parametrize("platform", ["tg", "yt"])
def test_the_old_names_are_no_command(platform: str, command: str) -> None:
    """'The old names', of the report and of the family command."""
    result = runner.invoke(app, [platform, command])

    assert result.exit_code == 2
    assert f"No such command '{command}'" in result.output


# --- the report of the pairs across the platforms ------------------------


def test_the_cross_source_prints_its_report_and_nothing_of_the_platforms(
    cli_database: str,
) -> None:
    """'The pairs across the platforms alone' — and 'Signal Coverage Is
    Reported': the coverage, the summary line and the review list of those
    pairs, and no pair of a platform's own."""
    pairs_across(cli_database)
    seed_handle_group(cli_database)
    youtubes_own_pair(cli_database)

    result = runner.invoke(app, ["affiliates", "--source", "cross"])

    assert result.exit_code == 0, result.output
    assert (
        "descriptions (Telegram): 1 of 6 channels have one, 5 do not"
        in result.output
    )
    assert (
        "posts: 0 of the seeds link YouTube, 0 of them name no channel"
        in result.output
    )
    assert (
        "3 pair(s) proposed over 6 Telegram and 5 YouTube channels"
        in result.output
    )
    assert "@fake_notes" in result.output
    assert result.output.count("proposed") == 1
    assert "@tg_gonzo" not in result.output
    assert "@wombat" not in result.output


def test_every_source_prints_its_report_cross_last(cli_database: str) -> None:
    """'Every source': Telegram's report, YouTube's and the one of the
    pairs across the platforms."""
    pairs_across(cli_database)
    seed_handle_group(cli_database)
    youtubes_own_pair(cli_database)

    result = runner.invoke(app, ["affiliates", "--source", "all"])

    assert result.exit_code == 0, result.output
    lines = result.output.splitlines()
    telegram = next(i for i, line in enumerate(lines) if "@tg_gonzo" in line)
    youtube = next(i for i, line in enumerate(lines) if "@wombat_one" in line)
    across = next(
        i for i, line in enumerate(lines) if "@fake_notes Fake Notes" in line
    )
    assert telegram < youtube < across
    assert sum("proposed" in line for line in lines) == 3


def test_a_cross_row_shows_what_proposed_the_pair_and_the_line_decides_it(
    cli_database: str,
) -> None:
    """'A ranked row': the score, both channels and each signal with what
    it measured; and the line under it, run as printed, confirms the
    pair."""
    pairs_across(cli_database)

    result = runner.invoke(app, ["affiliates", "--source", "cross"])

    assert result.exit_code == 0, result.output
    [row, line] = [
        text for text in result.output.splitlines() if "fake_notes" in text
    ]
    assert row.startswith(" 1.600  @fake_notes Fake Notes")
    assert "@fake_notes Video One" in row
    assert row.endswith("handle:same  token:username:notes/2=0.56")
    assert line.strip() == "itgraph family tg:@fake_notes yt:@fake_notes"

    confirmed = runner.invoke(app, line.split()[1:])

    assert confirmed.exit_code == 0, confirmed.output
    assert decided_across(cli_database, "confirmed") == 1


def test_a_cross_row_shows_each_signal_with_what_it_measured(
    cli_database: str,
) -> None:
    """'A ranked row', with every signal fired: one column per signal, in
    the order of the weights, each with what it measured."""
    asyncio.run(every_signal_on_one_pair(Database(cli_database)))

    result = runner.invoke(app, ["affiliates", "--source", "cross"])

    assert result.exit_code == 0, result.output
    [row] = [
        text for text in result.output.splitlines() if "Fake Notes" in text
    ]
    assert row.endswith(
        "description:mutual  handle:same  title:same  "
        "token:username:notes/2=0.56  links:10 posts/10 days=1.00  "
        "videos:8, 3 through a chat"
    )


async def one_link_on_one_pair(
    database: Database, place: LinkPlace | None
) -> None:
    """A seed on each platform that the link signal alone proposes — the
    YouTube channel's link to the Telegram one — written where ``place``
    says."""
    await telegram(database, (NOTES_TG, "fake_notes", "Fake Notes", SEED))
    await youtube(database, (X1, SEED))
    await store(
        database,
        [
            proposed(
                (NOTES_TG, X1),
                0.5,
                description_direction=DescriptionDirection.YT_TO_TG,
                youtube_link_place=place,
            )
        ],
    )


@pytest.mark.parametrize(
    ("place", "said"),
    [
        # A pair measured before the place was stored, and one whose link
        # the description carried: the description's column.
        (None, "description:yt_to_tg"),
        (LinkPlace.DESCRIPTION, "description:yt_to_tg"),
        (LinkPlace.LISTED, "links:yt_to_tg"),
        (LinkPlace.BOTH, "description+links:yt_to_tg"),
    ],
)
def test_a_cross_row_says_where_the_link_was(
    cli_database: str, place: LinkPlace | None, said: str
) -> None:
    """The link signal's column names the place the YouTube channel wrote
    its link in, as the card does."""
    asyncio.run(one_link_on_one_pair(Database(cli_database), place))

    result = runner.invoke(app, ["affiliates", "--source", "cross"])

    assert result.exit_code == 0, result.output
    [row] = [
        text for text in result.output.splitlines() if "Fake Notes" in text
    ]
    assert row.endswith(said)


def test_a_decided_pair_across_the_platforms_is_shown_only_on_request(
    cli_database: str,
) -> None:
    """A decided pair leaves the list — the decision is what stops its
    being proposed — and `--all` shows it: kept, not deleted."""
    pairs_across(cli_database)
    runner.invoke(app, ["family", "tg:@fake_notes", "yt:@fake_notes"])

    pending = runner.invoke(app, ["affiliates", "--source", "cross"])
    everything = runner.invoke(
        app, ["affiliates", "--source", "cross", "--all"]
    )

    assert pending.exit_code == 0, pending.output
    assert len(pair_rows(pending.output)) == 2
    assert "tg:@fake_notes yt:@fake_notes" not in pending.output
    assert everything.exit_code == 0, everything.output
    assert len(pair_rows(everything.output)) == 3
    assert "itgraph family tg:@fake_notes yt:@fake_notes" in everything.output


def test_a_cross_row_names_a_channel_the_inventory_does_not_hold_by_its_id(
    cli_database: str,
) -> None:
    """'A channel the inventory does not hold': by its id, with neither a
    handle nor a status, on the row and on the line under it."""
    asyncio.run(
        a_pair_naming_a_channel_the_inventory_does_not_hold(
            Database(cli_database)
        )
    )

    result = runner.invoke(app, ["affiliates", "--source", "cross"])

    assert result.exit_code == 0, result.output
    [row, line] = [
        text for text in result.output.splitlines() if OUTSIDE in text
    ]
    assert f"seed       {OUTSIDE} " in row
    assert row.endswith("-          links:10 posts/10 days=1.00")
    assert line.strip() == f"itgraph family tg:@fake_notes yt:{OUTSIDE}"


def test_cross_pairs_with_no_seed_on_a_side_are_shown_on_request(
    cli_database: str,
) -> None:
    """'Hidden pairs on request': a pair with no seed on a side is left
    out of the list, and `--any-status` shows it with the others."""
    asyncio.run(seed_named(Database(cli_database), second=OUT_OF_SCOPE))

    hidden = runner.invoke(app, ["affiliates", "--source", "cross"])
    shown = runner.invoke(
        app, ["affiliates", "--source", "cross", "--any-status"]
    )

    assert hidden.exit_code == 0, hidden.output
    assert "@it_pod" not in hidden.output
    assert len(pair_rows(hidden.output)) == 2
    assert shown.exit_code == 0, shown.output
    assert "@it_pod" in shown.output
    assert len(pair_rows(shown.output)) == 3


def test_a_limit_bounds_the_list_of_the_pairs_across_the_platforms(
    cli_database: str,
) -> None:
    """'A bound on the list' for the third source: the highest-scoring
    pairs alone."""
    pairs_across(cli_database)

    result = runner.invoke(
        app, ["affiliates", "--source", "cross", "--limit", "1"]
    )

    assert result.exit_code == 0, result.output
    assert pair_rows(result.output) == ["1.600"]


def test_a_parameter_of_the_pairs_across_the_platforms_is_refused_under_another(
    cli_database: str,
) -> None:
    """'A parameter of the pairs across the platforms': named, and nothing
    written."""
    pairs_across(cli_database)
    seed_handle_group(cli_database)

    result = runner.invoke(
        app, ["affiliates", "--source", "tg", "--min-videos", "3"]
    )

    assert result.exit_code != 0
    assert (
        "--min-videos is read by the report of the pairs across the "
        "platforms alone: ask for it with --source cross or all"
    ) in flat(result.output)
    for table in ("tg_affiliation_runs", "affiliation_runs"):
        assert scalar(cli_database, f"SELECT count(*) FROM {table}") == 0
    assert (
        scalar(cli_database, "SELECT count(*) FROM tg_affiliation_candidates")
        == 0
    )


def test_a_parameter_reaches_the_report_of_the_pairs_across_the_platforms(
    cli_database: str,
) -> None:
    """'One platform's parameter under all' for the third source: under
    `all` its own parameter reaches its report and no other value moves;
    under `cross` the three reports' shared one and its own are each
    recorded by the run."""
    pairs_across(cli_database)

    everything = runner.invoke(app, ["affiliates", "--min-videos", "3"])

    assert everything.exit_code == 0, everything.output
    assert last_run(cli_database, "affiliation_runs", "min_videos") == 3
    assert (
        last_run(cli_database, "affiliation_runs", "min_token_coverage")
        == CROSS_DEFAULT_THRESHOLDS.min_token_coverage
    )
    assert (
        last_run(cli_database, "tg_affiliation_runs", "min_out_edges")
        == DEFAULT_THRESHOLDS.min_out_edges
    )

    result = runner.invoke(
        app,
        [
            "affiliates",
            "--source",
            "cross",
            "--min-token-coverage",
            "0.7",
            "--min-videos",
            "3",
            "--weight-links",
            "0.5",
        ],
    )

    assert result.exit_code == 0, result.output
    # 'Defaults are usable' and 'A run SHALL report the values it used':
    # the report says what the run ran with.
    assert "--min-token-coverage=0.7" in result.output
    assert "--min-videos=3" in result.output
    assert "--weight-links=0.5" in result.output
    for column, expected in (
        ("min_token_coverage", 0.7),
        ("min_videos", 3),
        ("weight_links", 0.5),
        ("weight_token", CROSS_DEFAULT_WEIGHTS.token),
    ):
        assert last_run(cli_database, "affiliation_runs", column) == expected


# --- what a parameter reaches -------------------------------------------


def test_a_parameter_both_reports_read_reaches_both(cli_database: str) -> None:
    """'Given, to both'."""
    both_awaiting_review(cli_database)

    result = runner.invoke(app, ["affiliates", "--min-token-coverage", "0.7"])

    assert result.exit_code == 0, result.output
    assert (
        last_run(cli_database, "tg_affiliation_runs", "min_token_coverage")
        == 0.7
    )
    assert (
        last_run(cli_database, "yt_affiliation_runs", "min_token_coverage")
        == 0.7
    )


def test_with_no_parameter_each_report_keeps_its_platforms_defaults(
    cli_database: str,
) -> None:
    """'Not given': each run records its own platform's documented values,
    the ones its old option default held."""
    both_awaiting_review(cli_database)

    result = runner.invoke(app, ["affiliates"])

    assert result.exit_code == 0, result.output
    for column, expected in (
        ("max_share_min", DEFAULT_THRESHOLDS.max_share_min),
        ("min_token_coverage", DEFAULT_THRESHOLDS.min_token_coverage),
        ("weight_handle", DEFAULT_WEIGHTS.handle),
    ):
        assert (
            last_run(cli_database, "tg_affiliation_runs", column) == expected
        )
    for column, expected in (
        ("min_token_coverage", YT_DEFAULT_THRESHOLDS.min_token_coverage),
        (
            "max_corroborated_channels",
            YT_DEFAULT_THRESHOLDS.max_corroborated_channels,
        ),
        ("weight_group", YT_DEFAULT_WEIGHTS.group),
    ):
        assert (
            last_run(cli_database, "yt_affiliation_runs", column) == expected
        )


@pytest.mark.parametrize(
    ("source", "flag", "alone"),
    [
        ("yt", "--max-share", "Telegram"),
        ("tg", "--max-corroborated-channels", "YouTube"),
        ("cross", "--max-share", "Telegram"),
    ],
)
def test_a_parameter_no_asked_source_reads_is_refused_by_name(
    cli_database: str, source: str, flag: str, alone: str
) -> None:
    """'A parameter no asked source reads': named, and nothing written on
    either platform."""
    both_awaiting_review(cli_database)

    result = runner.invoke(app, ["affiliates", "--source", source, flag, "7"])

    assert result.exit_code != 0
    assert (
        f"{flag} is read by the {alone} report alone: ask for it with "
        f"--source {'tg' if alone == 'Telegram' else 'yt'} or all"
    ) in flat(result.output)
    for table in ("tg_affiliation_runs", "yt_affiliation_runs"):
        assert scalar(cli_database, f"SELECT count(*) FROM {table}") == 0
    for table in ("tg_affiliation_candidates", "yt_affiliation_candidates"):
        assert scalar(cli_database, f"SELECT count(*) FROM {table}") == 0


def test_one_platforms_parameter_under_all_reaches_that_platform_alone(
    cli_database: str,
) -> None:
    """'One platform's parameter under all': the command runs, and one
    report is computed under it."""
    both_awaiting_review(cli_database)

    result = runner.invoke(
        app, ["affiliates", "--max-corroborated-channels", "7"]
    )

    assert result.exit_code == 0, result.output
    assert (
        last_run(
            cli_database, "yt_affiliation_runs", "max_corroborated_channels"
        )
        == 7
    )
    assert (
        last_run(cli_database, "tg_affiliation_runs", "min_out_edges")
        == DEFAULT_THRESHOLDS.min_out_edges
    )


def test_an_option_one_platform_alone_reads_says_which_in_its_help() -> None:
    result = runner.invoke(app, ["affiliates", "--help"])

    assert result.exit_code == 0, result.output
    helps = option_helps(result.output)
    assert helps["--max-share"].endswith("Read by the Telegram report alone.")
    assert helps["--edge-kind"].endswith("Read by the Telegram report alone.")
    assert helps["--weight-group"].endswith(
        "Read by the YouTube report alone."
    )
    assert helps["--min-videos"].endswith(
        "Read by the report of the pairs across the platforms alone."
    )
    # One every report reads names neither, and shows no default: each
    # report's is its own.
    assert "Read by" not in helps["--min-token-coverage"]
    assert "default" not in helps["--max-share"]


# --- the printed confirmation -------------------------------------------


def test_a_telegram_pairs_printed_line_names_the_platform_and_runs(
    cli_database: str,
) -> None:
    """'A Telegram pair': the line under the pair carries each channel's
    platform, and run as printed it confirms the pair."""
    seed_handle_group(cli_database, "notes", NOTES, satellites=("podcast",))

    result = runner.invoke(app, ["affiliates", "--source", "tg"])

    assert result.exit_code == 0, result.output
    line = printed_line(result.output, "tg")
    assert line == ["family", "tg:@tg_notes", "tg:@podcast_notes"]

    confirmed = runner.invoke(app, line)

    assert confirmed.exit_code == 0, confirmed.output
    assert "1 pairs recorded; family of 2 channels" in confirmed.output
    assert decided(cli_database, "tg", "confirmed") == 1


def test_a_youtube_groups_printed_line_names_each_channel_and_runs(
    cli_database: str,
) -> None:
    """'A YouTube group': every channel with its prefix, and run as
    printed it confirms every pair among them."""
    seed_youtube_group(cli_database)

    result = runner.invoke(app, ["affiliates", "--source", "yt"])

    assert result.exit_code == 0, result.output
    line = printed_line(result.output, "yt")
    assert line == [
        "family",
        "yt:@acmemain",
        "yt:@acmeblog",
        "yt:@acmeextra",
    ]

    confirmed = runner.invoke(app, line)

    assert confirmed.exit_code == 0, confirmed.output
    assert "3 pairs recorded; family of 3 channels" in confirmed.output


def test_a_printed_line_runs_though_the_other_inventory_holds_a_name(
    cli_database: str,
) -> None:
    """'A name both inventories hold': the Telegram pair is confirmed by
    its printed line, and the YouTube channel carrying the same name is
    not touched."""
    seed_handle_group(cli_database, "notes", NOTES, satellites=("podcast",))
    seed_titled(cli_database, (71, "pod_notes", "A Channel of Its Own"))

    result = runner.invoke(app, ["affiliates", "--source", "tg"])

    assert result.exit_code == 0, result.output
    confirmed = runner.invoke(app, printed_line(result.output, "tg"))

    assert confirmed.exit_code == 0, confirmed.output
    assert decided(cli_database, "tg", "confirmed") == 1
    assert scalar(
        cli_database, "SELECT count(*) FROM yt_affiliation_candidates"
    ) == (0)
    assert (
        scalar(cli_database, "SELECT count(*) FROM yt_channel_families") == 0
    )


# --- the family command --------------------------------------------------


def test_family_confirms_a_pair_named_with_its_platform(
    cli_database: str,
) -> None:
    """'Confirming a pair': recorded with when it was decided, and the two
    channels belong to one family."""
    seed_handle_group(cli_database, "notes", NOTES, satellites=("podcast",))

    result = runner.invoke(
        app, ["family", "tg:@tg_notes", "tg:@podcast_notes"]
    )

    assert result.exit_code == 0, result.output
    assert decided(cli_database, "tg", "confirmed") == 1
    assert (
        scalar(
            cli_database,
            "SELECT count(*) FROM tg_affiliation_candidates "
            "WHERE decision = 'confirmed' AND decided_at IS NOT NULL",
        )
        == 1
    )
    assert (
        scalar(cli_database, "SELECT count(*) FROM tg_channel_families") == 2
    )
    assert (
        scalar(
            cli_database,
            "SELECT count(DISTINCT family_key) FROM tg_channel_families",
        )
        == 1
    )


def test_family_rejects_a_pair_and_no_family_changes(
    cli_database: str,
) -> None:
    """'Rejecting a pair': recorded, and neither channel's family changes."""
    seed_youtube_group(cli_database)
    runner.invoke(app, ["family", "yt:@acmeblog", "yt:@acmeextra"])

    result = runner.invoke(
        app, ["family", "--reject", "yt:@acmemain", "yt:@acmeblog"]
    )

    assert result.exit_code == 0, result.output
    assert decided(cli_database, "yt", "rejected") == 1
    assert (
        scalar(cli_database, "SELECT count(*) FROM yt_channel_families") == 2
    )


def test_family_states_the_platform_on_its_result_lines(
    cli_database: str,
) -> None:
    """'One Family Command': a result line says which platform's channels
    it names — the platform's functions return their ids."""
    seed_handle_group(cli_database, "notes", NOTES, satellites=("podcast",))
    seed_youtube_group(cli_database)

    telegram = runner.invoke(
        app, ["family", f"tg:{NOTES}", f"tg:{NOTES + 1}", "--reject"]
    )
    runner.invoke(app, ["family", f"yt:{A}", f"yt:{B}"])
    youtube = runner.invoke(
        app, ["family", f"yt:{A}", f"yt:{B}", "--withdraw"]
    )

    assert telegram.exit_code == 0, telegram.output
    assert f"tg:{NOTES} and tg:{NOTES + 1}: not affiliated" in telegram.output
    assert youtube.exit_code == 0, youtube.output
    assert f"yt:{A} and yt:{B}: decision withdrawn" in youtube.output


@pytest.mark.parametrize(
    "statement",
    [
        ["yt:@acmemain", "yt:@acmeblog", "yt:@acmeextra", "--reject"],
        ["yt:@acmemain", "yt:@acmeblog", "--reject", "--withdraw"],
    ],
    ids=["a rejection takes three", "two statements at once"],
)
def test_family_refuses_a_statement_that_names_no_pair(
    cli_database: str, statement: list[str]
) -> None:
    """'A rejection takes two' and 'Two statements at once'."""
    seed_youtube_group(cli_database)

    result = runner.invoke(app, ["family", *statement])

    assert result.exit_code != 0
    assert (
        scalar(
            cli_database,
            "SELECT count(*) FROM yt_affiliation_candidates WHERE decision IS NOT NULL",
        )
        == 0
    )


def test_family_rejects_over_a_token(cli_database: str) -> None:
    """'A token': every pending pair the token proposed on YouTube."""
    seed_youtube_group(cli_database)
    runner.invoke(app, ["affiliates", "--source", "yt"])

    result = runner.invoke(app, ["family", "--reject-token", "acme"])

    assert result.exit_code == 0, result.output
    assert "3 pairs rejected over token 'acme'" in result.output
    assert decided(cli_database, "yt", "rejected") == 3


def test_a_malformed_statement_opens_no_session(
    cli_database: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The options are checked before any session opens."""

    def refuse(*args: Any, **kwargs: Any) -> None:
        raise AssertionError("a malformed statement opened a session")

    monkeypatch.setattr(Database, "__init__", refuse)
    for statement in (
        ["@tg_gonzo"],
        ["yt:@acmemain", "yt:@acmeblog", "yt:@acmeextra", "--reject"],
        ["--reject-all", "yt:@acmemain"],
        ["yt:@acmemain", "--reject-token", "acme"],
    ):
        result = runner.invoke(app, ["family", *statement])

        assert result.exit_code == 2, statement
        assert not isinstance(result.exception, AssertionError), statement


# --- how a channel is named ----------------------------------------------


@pytest.mark.parametrize(
    ("first", "second", "platform"),
    [("@tg_gonzo", "@logs_gonzo", "tg"), ("@acmemain", "@acmeblog", "yt")],
)
def test_a_bare_name_one_inventory_carries_acts_on_that_channel(
    cli_database: str, first: str, second: str, platform: str
) -> None:
    """'A bare name on one platform'."""
    both_awaiting_review(cli_database)

    result = runner.invoke(app, ["family", first, second])

    assert result.exit_code == 0, result.output
    assert decided(cli_database, platform, "confirmed") == 1
    assert (
        scalar(
            cli_database, f"SELECT count(*) FROM {platform}_channel_families"
        )
        == 2
    )


def test_a_bare_name_both_inventories_carry_is_refused_with_both_spellings(
    cli_database: str,
) -> None:
    """'A bare name on both platforms': refused until spelled with its
    platform, and nothing written."""
    both_awaiting_review(cli_database)
    seed_titled(cli_database, (31, "logs_gonzo", "A Channel of Its Own"))

    result = runner.invoke(app, ["family", "@tg_gonzo", "@logs_gonzo"])

    assert result.exit_code == 1
    assert (
        "@logs_gonzo is carried by a Telegram channel and a YouTube one: "
        "name it tg:@logs_gonzo or yt:@logs_gonzo"
    ) in result.stderr
    assert (
        scalar(cli_database, "SELECT count(*) FROM tg_channel_families") == 0
    )
    assert decided(cli_database, "tg", "confirmed") == 0


def test_a_prefixed_name_acts_on_its_platform_though_one_carries_it(
    cli_database: str,
) -> None:
    """'The prefixed name, though one platform carries it'."""
    both_awaiting_review(cli_database)

    result = runner.invoke(app, ["family", "tg:@tg_gonzo", "tg:@logs_gonzo"])

    assert result.exit_code == 0, result.output
    assert decided(cli_database, "tg", "confirmed") == 1
    assert decided(cli_database, "yt", "confirmed") == 0


def test_a_prefixed_name_its_platform_does_not_hold_fails_naming_it(
    cli_database: str,
) -> None:
    """'A prefixed name its platform does not hold': the platform's own
    message, nothing written, and the other platform's channel not
    acted on."""
    both_awaiting_review(cli_database)

    result = runner.invoke(app, ["family", "yt:@tg_gonzo", "yt:@logs_gonzo"])

    assert result.exit_code == 1
    assert "no YouTube channel @tg_gonzo in the inventory" in result.stderr
    assert (
        scalar(cli_database, "SELECT count(*) FROM tg_channel_families") == 0
    )
    assert decided(cli_database, "tg", "confirmed") == 0


def test_an_id_acts_on_the_channel_of_its_platform(cli_database: str) -> None:
    """'By id': a Telegram id names a Telegram channel, a YouTube id a
    YouTube one."""
    both_awaiting_review(cli_database)

    telegram = runner.invoke(app, ["family", str(KNOWN), str(KNOWN + 1)])
    youtube = runner.invoke(app, ["family", "--reject", A, B])

    assert telegram.exit_code == 0, telegram.output
    assert decided(cli_database, "tg", "confirmed") == 1
    assert youtube.exit_code == 0, youtube.output
    assert decided(cli_database, "yt", "rejected") == 1
    assert decided(cli_database, "yt", "confirmed") == 0


def test_an_unknown_bare_name_fails_writing_nothing(cli_database: str) -> None:
    """'An unknown bare name'."""
    both_awaiting_review(cli_database)

    result = runner.invoke(app, ["family", "@fake_nobody", "@tg_gonzo"])

    assert result.exit_code == 1
    assert "no channel @fake_nobody in either inventory" in result.stderr
    assert (
        scalar(cli_database, "SELECT count(*) FROM tg_channel_families") == 0
    )


def test_a_name_two_channels_of_one_platform_carry_keeps_that_platforms_error(
    cli_database: str,
) -> None:
    """Two rows on one platform keep that platform's own error, worded
    as its lookup words it."""
    both_awaiting_review(cli_database)
    seed_seed_channel(cli_database, KNOWN + 50, "fake_twice")
    seed_seed_channel(cli_database, KNOWN + 51, "fake_twice")

    result = runner.invoke(app, ["family", "@fake_twice", "@tg_gonzo"])

    assert result.exit_code == 1
    assert "@fake_twice matches 2 channels" in result.stderr
    assert "give the id instead" in result.stderr
    assert (
        scalar(cli_database, "SELECT count(*) FROM tg_channel_families") == 0
    )


# --- a statement of both platforms ---------------------------------------


def test_family_confirms_a_pair_across_the_platforms(
    cli_database: str,
) -> None:
    """'One channel of each platform': the pair across the platforms is
    recorded as confirmed, with when it was decided, and the two channels
    belong to one family."""
    pairs_across(cli_database)

    result = runner.invoke(app, ["family", "tg:@fake_notes", "yt:@fake_notes"])

    assert result.exit_code == 0, result.output
    assert "1 pairs recorded; family of 2 channels" in result.output
    assert decided_across(cli_database, "confirmed") == 1
    assert (
        scalar(
            cli_database,
            "SELECT count(*) FROM affiliation_candidates "
            "WHERE decision = 'confirmed' AND decided_at IS NOT NULL",
        )
        == 1
    )
    assert family_of(cli_database, f"tg:{NOTES_TG}") == family_of(
        cli_database, f"yt:{X1}"
    )


@pytest.mark.parametrize(
    ("statement", "platform", "family"),
    [
        (
            ["tg:@fake_notes", "tg:@fake_quiet", "yt:@it_pod"],
            "tg",
            (f"tg:{NOTES_TG}", f"tg:{QUIET_TG}", f"yt:{X2}"),
        ),
        (
            ["tg:@fake_notes", "yt:@fake_notes", "yt:@fake_quiet"],
            "yt",
            (f"tg:{NOTES_TG}", f"yt:{X1}", f"yt:{X3}"),
        ),
    ],
    ids=[
        "two Telegram channels and a YouTube one",
        "a Telegram channel and two YouTube ones",
    ],
)
def test_family_records_a_group_of_both_platforms_pair_by_pair(
    cli_database: str,
    statement: list[str],
    platform: str,
    family: tuple[str, str, str],
) -> None:
    """'A group of both platforms': the two channels of one platform as one
    confirmed pair in that platform's pairs, each of them with the third
    channel across the platforms, and all three channels in one family."""
    pairs_across(cli_database)

    result = runner.invoke(app, ["family", *statement, "--note", "one author"])

    assert result.exit_code == 0, result.output
    assert "3 pairs recorded; family of 3 channels" in result.output
    assert decided(cli_database, platform, "confirmed") == 1
    assert decided_across(cli_database, "confirmed") == 2
    # The note reaches every pair the statement recorded.
    for table in (
        f"{platform}_affiliation_candidates",
        "affiliation_candidates",
    ):
        assert scalar(
            cli_database,
            f"SELECT array_agg(DISTINCT decision_note) FROM {table} "
            "WHERE decision = 'confirmed'",
        ) == ["one author"]
    families = {family_of(cli_database, channel) for channel in family}
    assert len(families) == 1
    assert None not in families


def test_family_rejects_and_withdraws_a_pair_across_the_platforms(
    cli_database: str,
) -> None:
    """`--reject` and `--withdraw` take one channel of each platform, and
    the line says which is which."""
    pairs_across(cli_database)

    rejected = runner.invoke(
        app, ["family", "--reject", "tg:@fake_notes", "yt:@fake_quiet"]
    )

    assert rejected.exit_code == 0, rejected.output
    assert (
        rejected.output.strip() == f"tg:{NOTES_TG} and yt:{X3}: not affiliated"
    )
    assert decided_across(cli_database, "rejected") == 1

    withdrawn = runner.invoke(
        app, ["family", "--withdraw", "tg:@fake_notes", "yt:@fake_quiet"]
    )

    assert withdrawn.exit_code == 0, withdrawn.output
    assert (
        withdrawn.output.strip()
        == f"tg:{NOTES_TG} and yt:{X3}: decision withdrawn"
    )
    assert decided_across(cli_database, "rejected") == 0
    assert scalar(cli_database, "SELECT count(*) FROM channel_families") == 0


@pytest.mark.parametrize(
    "statement",
    [
        ["tg:@fake_notes", "yt:UCfakeChannel0000000000b"],
        ["tg:@fake_notes", "tg:@fake_quiet", "yt:UCfakeChannel0000000000b"],
    ],
    ids=["a pair", "a group, nothing of it written"],
)
def test_family_refuses_a_youtube_channel_the_inventory_does_not_hold(
    cli_database: str, statement: list[str]
) -> None:
    """'A YouTube channel the inventory does not hold': as for an unknown
    channel, and nothing written — of a group either."""
    pairs_across(cli_database)

    result = runner.invoke(app, ["family", *statement])

    assert result.exit_code == 1
    assert (
        "no YouTube channel UCfakeChannel0000000000b in the inventory"
        in result.stderr
    )
    assert scalar(cli_database, "SELECT count(*) FROM channel_families") == 0
    assert decided(cli_database, "tg", "confirmed") == 0
    assert decided_across(cli_database, "confirmed") == 0


# --- the bulk rejection --------------------------------------------------


def test_reject_all_rejects_every_list_shown_pairs_and_no_hidden_one(
    cli_database: str,
) -> None:
    """'Both platforms', 'Both platforms at once' and 'The pairs across the
    platforms': every shown pending pair on each list with when it was
    decided, every hidden pair left as it was."""
    every_list_awaiting_review(cli_database)

    result = runner.invoke(
        app, ["family", "--reject-all", "--note", "a noisy run"], input="yes\n"
    )

    assert result.exit_code == 0, result.output
    for said, table, many in (
        ("3 Telegram pairs rejected", "tg_affiliation_candidates", 3),
        ("2 YouTube pairs rejected", "yt_affiliation_candidates", 2),
        (
            "2 pairs across the platforms rejected",
            "affiliation_candidates",
            2,
        ),
    ):
        assert said in result.output
        assert (
            scalar(
                cli_database,
                f"SELECT count(*) FROM {table} "
                "WHERE decision = 'rejected' AND decided_at IS NOT NULL "
                "AND decision_note = 'a noisy run'",
            )
            == many
        )
    assert (
        decision_on(cli_database, "tg_affiliation_candidates", HIDDEN_TELEGRAM)
        == "pending"
    )
    assert (
        decision_on(cli_database, "yt_affiliation_candidates", HIDDEN_YOUTUBE)
        == "pending"
    )
    assert decision_across_on(cli_database, (POD_TG, X2)) == "pending"


def test_reject_all_asks_once_naming_each_list_and_takes_only_yes(
    cli_database: str,
) -> None:
    """'The confirmation names each platform': the three counts, the
    warning, and any answer but `yes` writes nothing on any list.

    YouTube's own pair is confirmed beforehand, so that no two lists
    await the same number.
    """
    every_list_awaiting_review(cli_database)
    runner.invoke(app, ["family", "yt:@wombat_one", "yt:@wombat_two"])

    declined = runner.invoke(app, ["family", "--reject-all"], input="no\n")
    eof = runner.invoke(app, ["family", "--reject-all"], input="")

    prompt = (
        "Telegram: 3 pairs await review; YouTube: 1; across the platforms: "
        "2. Rejecting records them all as not affiliated; undoing it "
        "afterwards is one pair at a time."
    )
    assert declined.exit_code == 1
    assert prompt in declined.output
    assert "Type yes to continue:" in declined.output
    assert "nothing written" in declined.output
    assert eof.exit_code == 1
    for table in (
        "tg_affiliation_candidates",
        "yt_affiliation_candidates",
        "affiliation_candidates",
    ):
        assert (
            scalar(
                cli_database,
                f"SELECT count(*) FROM {table} WHERE decision = 'rejected'",
            )
            == 0
        )


def test_reject_all_with_only_the_pairs_across_the_platforms_awaiting(
    cli_database: str,
) -> None:
    """The third list alone is enough to ask, and a list with nothing
    awaiting on it says zero."""
    pairs_across(cli_database)
    # Only the pairs across the platforms are detected: no list of a
    # platform's own holds a pair.
    runner.invoke(app, ["affiliates", "--source", "cross"])

    result = runner.invoke(app, ["family", "--reject-all"], input="yes\n")

    assert result.exit_code == 0, result.output
    assert (
        "Telegram: 0 pairs await review; YouTube: 0; across the platforms: 3."
        in result.output
    )
    assert "0 Telegram pairs rejected" in result.output
    assert "0 YouTube pairs rejected" in result.output
    assert "3 pairs across the platforms rejected" in result.output


def test_reject_all_with_nothing_awaiting_on_any_list_asks_nothing(
    cli_database: str,
) -> None:
    """'Nothing to reject': it writes nothing and asks nothing."""
    both_awaiting_review(cli_database)

    result = runner.invoke(app, ["family", "--reject-all"])

    assert result.exit_code == 0, result.output
    assert result.output.strip() == "nothing awaits review"
    for table in (
        "tg_affiliation_candidates",
        "yt_affiliation_candidates",
        "affiliation_candidates",
    ):
        assert (
            scalar(
                cli_database,
                f"SELECT count(*) FROM {table} WHERE decision IS NOT NULL",
            )
            == 0
        )


@pytest.mark.parametrize(
    "refusing",
    [
        "itgraph.db.yt_channels.reject_all",
        "itgraph.db.affiliation.reject_all",
    ],
    ids=["YouTube's statement", "the pairs across the platforms'"],
)
def test_a_refusal_on_a_later_list_leaves_the_earlier_ones_pending(
    cli_database: str,
    monkeypatch: pytest.MonkeyPatch,
    refusing: str,
) -> None:
    """One transaction over the three lists: what the lists before a
    refusing one wrote is taken back with its refusal."""

    def refuse(*args: Any, **kwargs: Any) -> int:
        raise RuntimeError("the statement was refused")

    monkeypatch.setattr(refusing, refuse)
    every_list_awaiting_review(cli_database)

    result = runner.invoke(app, ["family", "--reject-all"], input="yes\n")

    assert result.exit_code != 0
    for table in (
        "tg_affiliation_candidates",
        "yt_affiliation_candidates",
        "affiliation_candidates",
    ):
        assert (
            scalar(
                cli_database,
                f"SELECT count(*) FROM {table} WHERE decision = 'rejected'",
            )
            == 0
        )
