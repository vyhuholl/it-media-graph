"""The YouTube half of `itgraph affiliates` and `itgraph family`.

``test_tg_cli.py``'s affiliation tests, carried over to the YouTube tables:
the list is ranked with its evidence on screen, a re-run never touches
a decision, and the family commands record what the review decided. What
is YouTube's own here is the corroborated-group block — one decision for
a whole token's carriers, bounded honestly under ``--limit`` — and the
token rejection that prices a noisy block at one review. What the two
platforms' commands share once merged is ``test_affiliation_cli.py``'s.
"""

import asyncio
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest
from sqlalchemy import text
from typer.testing import CliRunner
from ytfakes import channel_id, channel_resource

from itgraph.cli import app
from itgraph.db.models import ChannelStatus, YtChannel, YtChannelKind, YtLang
from itgraph.db.session import Database
from itgraph.db.yt_channels import create_channels, store_payloads

runner = CliRunner()

A = channel_id(1)
B = channel_id(2)
C = channel_id(3)
D = channel_id(4)
E = channel_id(5)


@pytest.fixture
def offline(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Any attempt to build an HTTP client fails the command."""

    def refuse(*args: Any, **kwargs: Any) -> None:
        raise AssertionError("an offline command built an HTTP client")

    monkeypatch.setattr(httpx.AsyncClient, "__init__", refuse)
    yield


def seed_affiliation_fixture(url: str) -> None:
    """A corroborated group of three, two unconnected channels.

    ``A``'s description names ``B`` by id link and all three titles carry
    ``acme``, so the group signal proposes every pair among them; the
    reference also fires on the pair it named. ``D`` and ``E`` share no
    token with anything, so the list holds exactly the group.
    """

    async def build() -> None:
        database = Database(url)
        try:
            async with database.session() as session:
                await create_channels(session, [A, B, C, D, E])
                payloads: dict[str, dict[str, Any]] = {
                    A: channel_resource(1, handle="acmemain"),
                    B: channel_resource(2, handle="acmeblog"),
                    C: channel_resource(3, handle="acmeextra"),
                    D: channel_resource(4, handle="deltadiary"),
                    E: channel_resource(5, handle="echoessays"),
                }
                for channel, title in (
                    (A, "Acme Show"),
                    (B, "Acme Blog"),
                    (C, "Acme Extra"),
                    (D, "Delta Diary"),
                    (E, "Echo Essays"),
                ):
                    payloads[channel]["snippet"]["title"] = title
                payloads[A]["snippet"]["description"] = (
                    f"We also run youtube.com/channel/{B}"
                )
                await store_payloads(
                    session, payloads, fetched_at=datetime.now(UTC)
                )
                for channel in (A, B, C, D, E):
                    record = await session.get(YtChannel, channel)
                    assert record is not None
                    record.status = ChannelStatus.SEED
                    record.kind = YtChannelKind.PERSONAL
                    record.lang = YtLang.EN
        finally:
            await database.dispose()

    asyncio.run(build())


def seed_undescribed_fixture(url: str) -> None:
    """Three seed channels with payloads that carry no description.

    The shape a fresh inventory has before the first `yt refresh`
    completes: titles to read, nothing for the two description-reading
    signals to look at.
    """

    async def build() -> None:
        database = Database(url)
        try:
            async with database.session() as session:
                await create_channels(session, [A, B, C])
                payloads: dict[str, dict[str, Any]] = {}
                for channel, number, handle, title in (
                    (A, 1, "kindredshow", "Kindred Show"),
                    (B, 2, "kindredblog", "Kindred Blog"),
                    (C, 3, "kindredpod", "Kindred Pod"),
                ):
                    payload = channel_resource(number, handle=handle)
                    payload["snippet"]["title"] = title
                    # Absent, not empty: a channel YouTube has no
                    # description for says so by omitting the field.
                    del payload["snippet"]["description"]
                    payloads[channel] = payload
                await store_payloads(
                    session, payloads, fetched_at=datetime.now(UTC)
                )
                for channel in (A, B, C):
                    record = await session.get(YtChannel, channel)
                    assert record is not None
                    record.status = ChannelStatus.SEED
                    record.kind = YtChannelKind.PERSONAL
                    record.lang = YtLang.EN
        finally:
            await database.dispose()

    asyncio.run(build())


def scalar(url: str, statement: str) -> Any:
    """One value out of the throwaway database, for what was written."""

    async def read() -> Any:
        database = Database(url)
        try:
            async with database.session() as session:
                return await session.scalar(text(statement))
        finally:
            await database.dispose()

    return asyncio.run(read())


def seed_titled(url: str, *named: tuple[int, str, str]) -> None:
    """Seed channels given as ``(number, handle, title)``, each a seed
    whose description names nobody: what is left to read is the names."""

    async def build() -> None:
        database = Database(url)
        try:
            async with database.session() as session:
                ids = [channel_id(number) for number, _, _ in named]
                await create_channels(session, ids)
                await store_payloads(
                    session,
                    {
                        channel_id(number): channel_resource(
                            number, handle=handle, title=title
                        )
                        for number, handle, title in named
                    },
                    fetched_at=datetime.now(UTC),
                )
                for channel in ids:
                    record = await session.get(YtChannel, channel)
                    assert record is not None
                    record.status = ChannelStatus.SEED
                    record.kind = YtChannelKind.PERSONAL
                    record.lang = YtLang.EN
        finally:
            await database.dispose()

    asyncio.run(build())


def seed_a_pair_rejected_under_the_old_rule(url: str) -> None:
    """Between ``A`` and ``B`` a pair the old rule measured and the
    operator rejected: its token stored and no field beside it."""

    async def build() -> None:
        database = Database(url)
        try:
            async with database.session() as session:
                await session.execute(
                    text(
                        "INSERT INTO yt_affiliation_candidates "
                        "(channel_a, channel_b, score, shared_token, "
                        "shared_token_channels, decision, decided_at) "
                        "VALUES (:a, :b, 0.4, 'kindred', 2, 'rejected', now())"
                    ),
                    {"a": A, "b": B},
                )
        finally:
            await database.dispose()

    asyncio.run(build())


# --- the list -----------------------------------------------------------


def test_affiliates_ranks_pairs_and_shows_its_evidence(
    cli_database: str, offline: None
) -> None:
    seed_affiliation_fixture(cli_database)

    result = runner.invoke(app, ["affiliates", "--source", "yt"])

    assert result.exit_code == 0, result.output
    assert "candidate pairs proposed" in result.output
    # The evidence is on screen, not folded into the score.
    assert "group:acme/3" in result.output
    assert "ref:a_to_b" in result.output
    # The block carries the confirmation, ready to run.
    assert "token acme — 3 channels, 3 pairs" in result.output
    assert (
        "itgraph family yt:@acmemain yt:@acmeblog yt:@acmeextra"
        in result.output
    )


def test_affiliates_shows_a_multi_signal_pair_once_with_all_evidence(
    cli_database: str, offline: None
) -> None:
    """The pair the reference itself named carries two facts, and both
    are named — once, inside its group."""
    seed_affiliation_fixture(cli_database)

    result = runner.invoke(app, ["affiliates", "--source", "yt"])

    # The block's confirmation names every handle of the group as well;
    # what is counted here are the pair's own lines.
    lines = [
        line
        for line in result.output.splitlines()
        if "@acmemain" in line
        and "@acmeblog" in line
        and not line.startswith("  itgraph family")
    ]
    assert len(lines) == 1
    assert "group:acme/3" in lines[0]
    assert "ref:a_to_b" in lines[0]


def test_affiliates_reports_coverage(cli_database: str, offline: None) -> None:
    seed_affiliation_fixture(cli_database)

    result = runner.invoke(app, ["affiliates", "--source", "yt"])

    assert "payloads: 5 of 5 channels have one, 0 do not" in result.output
    assert "descriptions: 5 of 5 channels have one" in result.output


def test_affiliates_group_weight_reaches_the_score(
    cli_database: str, offline: None
) -> None:
    """Settable per run, as the spec asks: the group's weight doubles what
    every pair scores for it, the ones it alone proposes included."""
    seed_affiliation_fixture(cli_database)

    default = runner.invoke(app, ["affiliates", "--source", "yt"])
    heavier = runner.invoke(
        app, ["affiliates", "--source", "yt", "--weight-group", "2.0"]
    )

    assert heavier.exit_code == 0, heavier.output
    assert " 1.000  " in default.output
    assert " 2.500  " not in default.output
    assert " 2.000  " in heavier.output
    assert " 2.500  " in heavier.output


def test_affiliates_reads_a_token_from_handles(
    cli_database: str, offline: None
) -> None:
    """A handle is a name of its own: the titles share nothing."""
    seed_titled(
        cli_database,
        (1, "fakey_one", "Alpha One"),
        (2, "fakey_two", "Beta Two"),
    )

    result = runner.invoke(app, ["affiliates", "--source", "yt"])

    assert result.exit_code == 0, result.output
    assert "1 candidate pairs proposed over 2 channels" in result.output
    assert "token:handle:fakey/2" in result.output


def test_affiliates_minimum_coverage_gates_the_token_signal(
    cli_database: str, offline: None
) -> None:
    """One word in each of three titles, too little of each of them: under
    the default minimum nothing is proposed on it, and under a lower one
    the three pairs."""
    seed_titled(
        cli_database,
        (1, "acmeshow", "Acme Show"),
        (2, "acmeblog", "Acme Blog"),
        (3, "acmepod", "Acme Pod"),
    )

    default = runner.invoke(app, ["affiliates", "--source", "yt"])
    lowered = runner.invoke(
        app, ["affiliates", "--source", "yt", "--min-token-coverage", "0.4"]
    )

    assert default.exit_code == 0, default.output
    assert "0 candidate pairs proposed over 3 channels" in default.output
    assert lowered.exit_code == 0, lowered.output
    assert "3 candidate pairs proposed over 3 channels" in lowered.output
    assert lowered.output.count("token:title:acme/3") == 3


def test_affiliates_reports_a_pair_measured_before_the_token_named_its_name(
    cli_database: str, offline: None
) -> None:
    """Titles sharing one token under the gate: the run proposes nothing
    on them, and the pair stays as the old rule left it."""
    seed_titled(
        cli_database,
        (1, "kindreddaily", "Kindred Daily"),
        (2, "kindredshow", "Kindred Show"),
    )
    seed_a_pair_rejected_under_the_old_rule(cli_database)

    result = runner.invoke(app, ["affiliates", "--source", "yt", "--all"])

    assert result.exit_code == 0, result.output
    # Said as it was before the token said which name it sat in.
    assert "token:kindred/2" in result.output
    assert "token:title:" not in result.output


def test_affiliates_says_when_a_signal_could_not_run(
    cli_database: str, offline: None
) -> None:
    """No descriptions anywhere: the two signals that read them have
    looked nowhere, and the report must not read as their having found
    nothing — the token signal still has work to show."""
    seed_undescribed_fixture(cli_database)

    result = runner.invoke(app, ["affiliates", "--source", "yt"])

    assert result.exit_code == 0, result.output
    assert "payloads: 3 of 3 channels have one, 0 do not" in result.output
    assert "descriptions: 0 of 3 channels have one" in result.output
    assert "produced nothing for lack of data" in result.output
    assert "`itgraph yt refresh`" in result.output
    # What could run, did: the run found something, so the lack-of-data
    # line cannot be read as an empty result.
    assert "3 candidate pairs proposed over 3 channels" in result.output
    # Said by the name it was read from: the handles are single words.
    assert result.output.count("token:title:kindred/3") == 3


def test_affiliates_writes_no_family_link(
    cli_database: str, offline: None
) -> None:
    """The one thing detection may never do, whatever the scores."""
    seed_affiliation_fixture(cli_database)

    result = runner.invoke(app, ["affiliates", "--source", "yt"])
    assert result.exit_code == 0, result.output

    assert (
        scalar(cli_database, "SELECT count(*) FROM yt_channel_families") == 0
    )


def test_affiliates_refuses_a_parameter_and_writes_nothing(
    cli_database: str, offline: None
) -> None:
    seed_affiliation_fixture(cli_database)

    result = runner.invoke(
        app, ["affiliates", "--source", "yt", "--max-token-channels", "1"]
    )

    assert result.exit_code != 0
    assert "max_token_channels" in result.output
    assert (
        scalar(cli_database, "SELECT count(*) FROM yt_affiliation_candidates")
        == 0
    )
    assert (
        scalar(cli_database, "SELECT count(*) FROM yt_affiliation_runs") == 0
    )


def test_affiliates_refuses_a_minimum_coverage_outside_its_range(
    cli_database: str, offline: None
) -> None:
    seed_affiliation_fixture(cli_database)

    for outside in ("0", "1.5"):
        result = runner.invoke(
            app,
            ["affiliates", "--source", "yt", "--min-token-coverage", outside],
        )

        assert result.exit_code != 0
        assert "min_token_coverage" in result.output

    assert (
        scalar(cli_database, "SELECT count(*) FROM yt_affiliation_runs") == 0
    )


def test_affiliates_states_what_awaits_review(
    cli_database: str, offline: None
) -> None:
    """Both counts, because they diverge for two different reasons."""
    seed_affiliation_fixture(cli_database)

    runner.invoke(app, ["family", f"yt:{A}", f"yt:{B}", "--reject"])
    result = runner.invoke(app, ["affiliates", "--source", "yt"])

    assert result.exit_code == 0, result.output
    # Proposed still counts the rejected pair — it is computed, stored and
    # kept inspectable — while the review list hides it.
    assert "3 candidate pairs proposed over 5 channels" in result.output
    assert "2 awaiting review" in result.output


def test_affiliates_hides_a_pair_with_no_seed_in_it(
    cli_database: str, offline: None
) -> None:
    seed_affiliation_fixture(cli_database)

    async def kindred_and_unreviewed() -> None:
        """Give D and E two shared tokens to pair on, then take both out
        of scope: the pair is computed and stored either way, and hidden
        only from the reading."""
        database = Database(cli_database)
        try:
            async with database.session() as session:
                await store_payloads(
                    session,
                    {
                        D: channel_resource(
                            4, handle="deltadiary", title="Kindred Diary Show"
                        ),
                        E: channel_resource(
                            5, handle="echoessays", title="Kindred Diary Talks"
                        ),
                    },
                    fetched_at=datetime.now(UTC),
                )
                for channel in (D, E):
                    record = await session.get(YtChannel, channel)
                    assert record is not None
                    record.status = ChannelStatus.CANDIDATE
                    record.kind = None
                    record.lang = None
        finally:
            await database.dispose()

    asyncio.run(kindred_and_unreviewed())

    hidden = runner.invoke(app, ["affiliates", "--source", "yt"])
    shown = runner.invoke(
        app, ["affiliates", "--source", "yt", "--any-status"]
    )

    assert hidden.exit_code == 0, hidden.output
    assert "@deltadiary" not in hidden.output
    # Computed and stored either way — only the reading is narrowed.
    assert "4 candidate pairs proposed over 5 channels" in hidden.output
    assert "3 awaiting review" in hidden.output
    assert "@deltadiary" in shown.output


# --- the block under a bound --------------------------------------------


def test_a_truncated_block_says_what_is_not_shown(
    cli_database: str, offline: None
) -> None:
    seed_affiliation_fixture(cli_database)

    result = runner.invoke(
        app, ["affiliates", "--source", "yt", "--limit", "2"]
    )

    assert result.exit_code == 0, result.output
    # The bound holds over pairs; the block it cut says so, and still
    # names every channel a confirmation would have to mention.
    assert "token acme — 3 channels, 3 pairs, 1 not shown" in result.output
    assert (
        "itgraph family yt:@acmemain yt:@acmeblog yt:@acmeextra"
        in result.output
    )


def test_a_partly_decided_group_shows_the_rest(
    cli_database: str, offline: None
) -> None:
    seed_affiliation_fixture(cli_database)
    runner.invoke(app, ["affiliates", "--source", "yt"])

    confirmed = runner.invoke(app, ["family", f"yt:{B}", f"yt:{C}"])
    result = runner.invoke(app, ["affiliates", "--source", "yt"])

    assert confirmed.exit_code == 0, confirmed.output
    assert result.exit_code == 0, result.output
    assert "token acme — 3 channels, 2 pairs" in result.output
    # The decided pair left the review list; the rest stayed a group.
    assert "@acmeblog" in result.output
    assert "2 candidate pairs proposed over 5 channels" in result.output


def test_the_confirm_line_wraps_as_a_shell_reads_it(
    cli_database: str, offline: None
) -> None:
    """A block of real size names more channels than one line holds."""

    async def build() -> None:
        database = Database(cli_database)
        try:
            async with database.session() as session:
                ids = [channel_id(10 + n) for n in range(12)]
                await create_channels(session, ids)
                payloads: dict[str, dict[str, Any]] = {}
                for n, channel in enumerate(ids, 10):
                    payload = channel_resource(n, handle=f"acmebranch{n}")
                    # Digits are too short to be tokens, so the one token
                    # the titles share is the one under test.
                    payload["snippet"]["title"] = f"Acme {n}"
                    payloads[channel] = payload
                payloads[ids[0]]["snippet"]["description"] = (
                    f"We also run youtube.com/channel/{ids[1]}"
                )
                await store_payloads(
                    session, payloads, fetched_at=datetime.now(UTC)
                )
                for channel in ids:
                    record = await session.get(YtChannel, channel)
                    assert record is not None
                    record.status = ChannelStatus.SEED
                    record.kind = YtChannelKind.PERSONAL
                    record.lang = YtLang.EN
        finally:
            await database.dispose()

    asyncio.run(build())

    result = runner.invoke(app, ["affiliates", "--source", "yt"])

    assert result.exit_code == 0, result.output
    assert "token acme — 12 channels, 66 pairs" in result.output
    lines = result.output.splitlines()
    start = next(
        index
        for index, line in enumerate(lines)
        if line.startswith("  itgraph family")
    )
    confirm = []
    for line in lines[start:]:
        confirm.append(line)
        if not line.endswith("\\"):
            break
    assert len(confirm) > 1
    # Every line but the last carries the shell's continuation, so the
    # wrapped command is one command.
    assert all(line.endswith("\\") for line in confirm[:-1])
    assert not confirm[-1].endswith("\\")


# --- the decisions ------------------------------------------------------


def test_family_confirms_and_the_run_leaves_it_alone(
    cli_database: str, offline: None
) -> None:
    seed_affiliation_fixture(cli_database)

    confirmed = runner.invoke(app, ["family", "yt:@acmemain", "yt:@acmeblog"])
    after = runner.invoke(app, ["affiliates", "--source", "yt"])
    everything = runner.invoke(app, ["affiliates", "--source", "yt", "--all"])

    assert confirmed.exit_code == 0, confirmed.output
    assert "1 pairs recorded; family of 2 channels" in confirmed.output
    # The confirmed pair is not proposed again, and stays inspectable.
    assert "2 candidate pairs proposed over 5 channels" in after.output
    assert "@acmemain" in after.output
    assert "@acmemain" in everything.output


def test_family_rejects_and_the_pair_leaves_the_review_list(
    cli_database: str, offline: None
) -> None:
    seed_affiliation_fixture(cli_database)

    runner.invoke(app, ["affiliates", "--source", "yt"])
    rejected = runner.invoke(
        app,
        [
            "family",
            f"yt:{A}",
            f"yt:{B}",
            "--reject",
            "--note",
            "different owners",
        ],
    )
    pending = runner.invoke(app, ["affiliates", "--source", "yt"])
    everything = runner.invoke(app, ["affiliates", "--source", "yt", "--all"])

    assert rejected.exit_code == 0, rejected.output
    assert "not affiliated" in rejected.output
    assert "2 awaiting review" in pending.output
    # Kept, not deleted: the rejection is what stops it being proposed.
    assert (
        scalar(
            cli_database,
            "SELECT count(*) FROM yt_affiliation_candidates "
            "WHERE decision = 'rejected'",
        )
        == 1
    )
    assert "@acmemain" in everything.output


def test_family_rejects_a_whole_token(
    cli_database: str, offline: None
) -> None:
    seed_affiliation_fixture(cli_database)
    runner.invoke(app, ["affiliates", "--source", "yt"])
    runner.invoke(app, ["family", f"yt:{B}", f"yt:{C}"])

    rejected = runner.invoke(
        app, ["family", "--reject-token", "acme", "--note", "a subject"]
    )
    after = runner.invoke(app, ["affiliates", "--source", "yt"])

    assert rejected.exit_code == 0, rejected.output
    assert "2 pairs rejected over token 'acme'" in rejected.output
    assert "0 awaiting review" in after.output
    # The confirmed pair is untouched by the token's rejection.
    assert (
        scalar(
            cli_database,
            "SELECT count(*) FROM yt_affiliation_candidates "
            "WHERE decision = 'confirmed'",
        )
        == 1
    )
    assert (
        scalar(
            cli_database,
            "SELECT decision_note FROM yt_affiliation_candidates "
            "WHERE decision = 'rejected'",
        )
        == "a subject"
    )


def test_a_token_rejection_without_a_note_names_the_token(
    cli_database: str, offline: None
) -> None:
    seed_affiliation_fixture(cli_database)
    runner.invoke(app, ["affiliates", "--source", "yt"])

    rejected = runner.invoke(app, ["family", "--reject-token", "acme"])

    assert rejected.exit_code == 0, rejected.output
    assert (
        scalar(
            cli_database,
            "SELECT decision_note FROM yt_affiliation_candidates "
            "WHERE decision = 'rejected'",
        )
        == "token 'acme'"
    )


def test_family_reject_all_clears_the_review_list(
    cli_database: str, offline: None
) -> None:
    seed_affiliation_fixture(cli_database)
    runner.invoke(app, ["affiliates", "--source", "yt"])
    # One pair decided beforehand: a bulk rejection never rewrites a
    # decision, in either direction.
    runner.invoke(app, ["family", f"yt:{B}", f"yt:{C}"])

    result = runner.invoke(app, ["family", "--reject-all"], input="yes\n")
    after = runner.invoke(app, ["affiliates", "--source", "yt"])

    assert result.exit_code == 0, result.output
    assert (
        "Telegram: 0 pairs await review; YouTube: 2; across the platforms: 0."
        in result.output
    )
    assert "Type yes to continue:" in result.output
    assert "2 YouTube pairs rejected" in result.output
    assert "0 awaiting review" in after.output
    assert (
        scalar(
            cli_database,
            "SELECT count(*) FROM yt_affiliation_candidates "
            "WHERE decision = 'confirmed'",
        )
        == 1
    )
    assert (
        scalar(
            cli_database,
            "SELECT decision_note FROM yt_affiliation_candidates "
            "WHERE decision = 'rejected'",
        )
        == "--reject-all"
    )


def test_family_reject_all_declined_writes_nothing(
    cli_database: str, offline: None
) -> None:
    seed_affiliation_fixture(cli_database)
    runner.invoke(app, ["affiliates", "--source", "yt"])

    declined = runner.invoke(app, ["family", "--reject-all"], input="no\n")
    # Empty stdin is EOF: a non-interactive context declines rather than
    # hangs.
    eof = runner.invoke(app, ["family", "--reject-all"], input="")

    assert declined.exit_code == 1
    assert (
        "Telegram: 0 pairs await review; YouTube: 3; across the platforms: 0."
        in declined.output
    )
    assert "nothing written" in declined.output
    assert eof.exit_code == 1
    assert "nothing written" in eof.output
    assert (
        scalar(
            cli_database,
            "SELECT count(*) FROM yt_affiliation_candidates "
            "WHERE decision = 'rejected'",
        )
        == 0
    )


def test_family_reject_all_with_nothing_pending_prompts_nothing(
    cli_database: str,
) -> None:
    seed_affiliation_fixture(cli_database)

    result = runner.invoke(app, ["family", "--reject-all"])

    assert result.exit_code == 0, result.output
    assert "nothing awaits review" in result.output
    assert "Type yes" not in result.output


def test_family_reject_all_refuses_other_decisions_and_channels(
    cli_database: str,
) -> None:
    seed_affiliation_fixture(cli_database)

    with_token = runner.invoke(
        app, ["family", "--reject-all", "--reject-token", "acme"]
    )
    with_channels = runner.invoke(app, ["family", f"yt:{A}", "--reject-all"])
    and_reject = runner.invoke(
        app, ["family", f"yt:{A}", f"yt:{B}", "--reject", "--reject-all"]
    )

    assert with_token.exit_code != 0
    assert "at most one" in with_token.output
    assert with_channels.exit_code != 0
    assert "--reject-all takes no channels" in with_channels.output
    assert and_reject.exit_code != 0


def test_family_withdraws_a_confirmation(
    cli_database: str, offline: None
) -> None:
    seed_affiliation_fixture(cli_database)

    runner.invoke(app, ["family", f"yt:{A}", f"yt:{B}"])
    result = runner.invoke(app, ["family", f"yt:{A}", f"yt:{B}", "--withdraw"])
    after = runner.invoke(app, ["affiliates", "--source", "yt"])

    assert result.exit_code == 0, result.output
    assert "decision withdrawn" in result.output
    # The pair returns to being reviewable.
    assert "3 candidate pairs proposed" in after.output
    assert "@acmemain" in after.output


def test_family_refuses_shapes_that_name_no_pair(cli_database: str) -> None:

    one = runner.invoke(app, ["family", f"yt:{A}"])
    three = runner.invoke(
        app, ["family", f"yt:{A}", f"yt:{B}", f"yt:{C}", "--reject"]
    )
    both_flags = runner.invoke(
        app, ["family", f"yt:{A}", f"yt:{B}", "--reject", "--withdraw"]
    )
    token_and_channels = runner.invoke(
        app, ["family", f"yt:{A}", "--reject-token", "acme"]
    )

    assert one.exit_code != 0
    assert "at least two" in one.output
    assert three.exit_code != 0
    assert "exactly two" in three.output
    assert both_flags.exit_code != 0
    assert token_and_channels.exit_code != 0
    assert "takes no channels" in token_and_channels.output


def test_family_fails_on_an_unknown_channel_writing_nothing(
    cli_database: str, offline: None
) -> None:
    seed_affiliation_fixture(cli_database)

    result = runner.invoke(app, ["family", f"yt:{A}", f"yt:{channel_id(99)}"])

    assert result.exit_code != 0
    assert "no YouTube channel" in result.output
    assert (
        scalar(cli_database, "SELECT count(*) FROM yt_affiliation_candidates")
        == 0
    )
