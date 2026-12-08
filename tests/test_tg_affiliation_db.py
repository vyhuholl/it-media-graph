"""Storing runs and candidates.

The load-bearing property here is that re-running detection refreshes the
measurement and never the decision — that is what lets a threshold be
re-tried as often as the operator likes — and that a run takes back only
the hidden pairs no signal of it proposes.
"""

from datetime import UTC, datetime

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError

from itgraph.db.models import (
    AboutDirection,
    AffiliationDecision,
    AffiliationRun,
    DiscoverySource,
    EdgeKind,
    TokenField,
)
from itgraph.db.session import Database
from itgraph.db.tg_affiliation import (
    CandidateRow,
    list_candidates,
    load_inventory,
    record_run,
    upsert_candidates,
)
from itgraph.db.tg_channels import (
    DiscoveredChannel,
    confirm_affiliation,
    count_shown_pending,
    reject_affiliation,
    reject_all,
    upsert_channels,
)
from itgraph.tg.affiliation.detect import Candidate, Detection
from itgraph.tg.affiliation.run import run_detection
from itgraph.tg.affiliation.signals import Thresholds, Weights

A = 1001
B = 1002
C = 1003
D = 1004
E = 1005

BOTH_KINDS = [EdgeKind.FORWARD, EdgeKind.MENTION]

# Five channels whose usernames share nothing; the first two share a
# token in their titles, and no other pair does.
NAMED = {
    A: "Fakey One",
    B: "Fakey Two",
    C: "Kindred Hub",
    D: "Lonely Words",
    E: "Quiet Notes",
}


async def seed(database: Database, *, in_scope: bool = True) -> None:
    """Three channels, seeds by default.

    The listing hides a pair in which neither channel is a seed, so a
    fixture of unreviewed candidates would be invisible to every
    assertion below for a reason that has nothing to do with what is
    being tested.
    """
    async with database.session() as session:
        await upsert_channels(
            session,
            [
                DiscoveredChannel(
                    tg_id=tg_id,
                    username=f"example_{tg_id}",
                    title=f"Example {tg_id}",
                    is_chat=False,
                )
                for tg_id in (A, B, C)
            ],
            discovered_via=DiscoverySource.OWN_SUBSCRIPTIONS,
        )
        if in_scope:
            await session.execute(
                text("UPDATE tg_channels SET status = 'seed'")
            )


async def seed_named(
    database: Database, *, seeds: tuple[int, ...] = ()
) -> None:
    """The named channels, none in scope unless ``seeds`` names it."""
    async with database.session() as session:
        await upsert_channels(
            session,
            [
                DiscoveredChannel(
                    tg_id=tg_id,
                    username=f"channel{tg_id}",
                    title=title,
                    is_chat=False,
                )
                for tg_id, title in NAMED.items()
            ],
            discovered_via=DiscoverySource.OWN_SUBSCRIPTIONS,
        )
        if seeds:
            await session.execute(
                text(
                    "UPDATE tg_channels SET status = 'seed' WHERE tg_id = :one"
                ),
                [{"one": tg_id} for tg_id in seeds],
            )


async def detect(database: Database) -> None:
    """A run over the stored inventory, on the defaults."""
    await run_detection(
        database,
        thresholds=Thresholds(),
        weights=Weights(),
        edge_kinds=BOTH_KINDS,
    )


def a_detection(refs_outside: int = 0) -> Detection:
    return Detection(
        candidates=[],
        channels_scored=3,
        with_description=1,
        refs_outside_inventory=refs_outside,
    )


async def store(
    database: Database,
    candidates: list[Candidate],
    thresholds: Thresholds | None = None,
) -> int:
    async with database.session() as session:
        run_id = await record_run(
            session,
            a_detection(),
            thresholds=thresholds or Thresholds(),
            weights=Weights(),
            edge_kinds=BOTH_KINDS,
        )
        await upsert_candidates(session, candidates, run_id=run_id)
        return run_id


async def test_a_run_records_its_parameters_and_coverage(
    database: Database,
) -> None:
    await seed(database)
    async with database.session() as session:
        await record_run(
            session,
            a_detection(refs_outside=134),
            thresholds=Thresholds(max_share_min=0.55, min_token_coverage=0.55),
            weights=Weights(about=2.0),
            edge_kinds=[EdgeKind.FORWARD],
        )

    async with database.session() as session:
        row = (
            await session.execute(
                text(
                    "SELECT max_share_min, min_token_coverage, weight_about, "
                    "edge_kinds, refs_outside_inventory "
                    "FROM tg_affiliation_runs"
                )
            )
        ).one()

    assert row == (0.55, 0.55, 2.0, ["forward"], 134)


async def test_a_candidate_is_stored_with_its_evidence(
    database: Database,
) -> None:
    await seed(database)
    await store(
        database,
        [
            Candidate(
                pair=(A, B),
                score=1.4,
                about_direction=AboutDirection.MUTUAL,
                shared_token="gonzo",
                shared_token_channels=2,
                shared_token_field=TokenField.TITLE,
                shared_token_shared=1,
                shared_token_coverage=5 / 7,
            )
        ],
    )

    async with database.session() as session:
        rows = await list_candidates(session)

    assert len(rows) == 1
    assert rows[0].channel_a == A
    assert rows[0].about_direction == "mutual"
    assert rows[0].shared_token == "gonzo"
    assert rows[0].shared_token_field == "title"
    assert rows[0].shared_token_shared == 1
    assert rows[0].shared_token_coverage == pytest.approx(5 / 7)
    assert rows[0].username_a == f"example_{A}"


async def test_a_row_decided_before_the_gate_keeps_its_nulls(
    database: Database,
) -> None:
    """The three columns are the gate's. A row measured before it keeps
    its token and its carrier count with nothing in them — the values it
    was computed under stay as they were — which the check allows.

    Inserted the way such a row exists on disk: without the three.
    """
    await seed(database)
    run_id = await store(database, [])
    async with database.session() as session:
        await session.execute(
            text(
                "INSERT INTO tg_affiliation_candidates "
                "(channel_a, channel_b, score, run_id, shared_token, "
                "shared_token_channels, decision, decided_at) "
                "VALUES (:a, :b, 0.6, :run, 'example', 2, 'rejected', now())"
            ),
            {"a": A, "b": B, "run": run_id},
        )

    async with database.session() as session:
        rows = await list_candidates(session, include_decided=True)

    assert (rows[0].shared_token, rows[0].shared_token_channels) == (
        "example",
        2,
    )
    assert (
        rows[0].shared_token_field,
        rows[0].shared_token_shared,
        rows[0].shared_token_coverage,
    ) == (None, None, None)


@pytest.mark.parametrize(
    "evidence",
    [
        # Never without the token.
        ("NULL", "'title'", "1", "0.5"),
        # The three together.
        ("'example'", "'title'", "NULL", "0.5"),
        # A count, and a share.
        ("'example'", "'title'", "0", "0.5"),
        ("'example'", "'title'", "1", "1.5"),
        ("'example'", "'title'", "1", "0"),
    ],
)
async def test_shared_token_evidence_that_breaks_its_rules_is_refused(
    database: Database, evidence: tuple[str, str, str, str]
) -> None:
    """The check holds a row written by hand to what the signal writes:
    the token, its field, the count and the coverage, in that order."""
    await seed(database)
    run_id = await store(database, [])

    with pytest.raises(IntegrityError):
        async with database.session() as session:
            await session.execute(
                text(
                    "INSERT INTO tg_affiliation_candidates "
                    "(channel_a, channel_b, score, run_id, shared_token, "
                    "shared_token_field, shared_token_shared, "
                    "shared_token_coverage) "
                    f"VALUES (:a, :b, 1.0, :run, {', '.join(evidence)})"
                ),
                {"a": A, "b": B, "run": run_id},
            )


async def test_a_second_identical_run_writes_no_second_row(
    database: Database,
) -> None:
    await seed(database)
    candidate = Candidate(pair=(A, B), score=1.4, shared_token="gonzo")
    await store(database, [candidate])
    second_run = await store(database, [candidate])

    async with database.session() as session:
        rows = await list_candidates(session)
        run_id = (
            await session.execute(
                text("SELECT run_id FROM tg_affiliation_candidates")
            )
        ).scalar_one()

    assert len(rows) == 1
    assert run_id == second_run


async def test_a_new_threshold_refreshes_the_measurement(
    database: Database,
) -> None:
    await seed(database)
    await store(
        database,
        [
            Candidate(
                pair=(A, B), score=0.4, out_share=0.72, out_share_edges=25
            )
        ],
    )
    await store(
        database,
        [Candidate(pair=(A, B), score=1.9, shared_token="gonzo")],
    )

    async with database.session() as session:
        rows = await list_candidates(session)

    assert rows[0].score == 1.9
    assert rows[0].shared_token == "gonzo"
    # The share no longer fires under the new thresholds, so it must stop
    # claiming it did.
    assert rows[0].out_share is None


async def test_a_recorded_decision_survives_a_rerun(
    database: Database,
) -> None:
    await seed(database)
    await store(database, [Candidate(pair=(A, B), score=0.4)])

    async with database.session() as session:
        await session.execute(
            text(
                "UPDATE tg_affiliation_candidates SET decision = 'confirmed', "
                "decided_at = :now, decision_note = 'same author'"
            ),
            {"now": datetime.now(UTC)},
        )

    await store(database, [Candidate(pair=(A, B), score=1.9)])

    async with database.session() as session:
        row = (
            await session.execute(
                text(
                    "SELECT decision::text, decision_note, score "
                    "FROM tg_affiliation_candidates"
                )
            )
        ).one()

    assert row == ("confirmed", "same author", 1.9)


async def test_a_decided_pair_leaves_the_review_list_but_stays_readable(
    database: Database,
) -> None:
    await seed(database)
    await store(
        database,
        [Candidate(pair=(A, B), score=0.9), Candidate(pair=(A, C), score=0.5)],
    )

    async with database.session() as session:
        await session.execute(
            text(
                "UPDATE tg_affiliation_candidates SET decision = 'rejected', "
                "decided_at = :now WHERE channel_b = :b"
            ),
            {"now": datetime.now(UTC), "b": B},
        )

    async with database.session() as session:
        pending = await list_candidates(session)
        everything = await list_candidates(session, include_decided=True)

    assert [row.channel_b for row in pending] == [C]
    assert len(everything) == 2


async def test_reject_all_clears_the_list_and_only_the_list(
    database: Database,
) -> None:
    """The bulk statement answers the list the operator reads: shown
    pending pairs are rejected with when and why, a pair decided one by
    one keeps that decision, and a hidden pair — no seed on either side —
    stays pending for a channel accepted later."""
    await seed(database, in_scope=False)
    async with database.session() as session:
        await session.execute(
            text(
                "UPDATE tg_channels SET status = 'seed' "
                "WHERE tg_id IN (:a, :b)"
            ),
            {"a": A, "b": B},
        )
        await upsert_channels(
            session,
            [
                DiscoveredChannel(
                    tg_id=D,
                    username="example_d",
                    title="Example D",
                    is_chat=False,
                )
            ],
            discovered_via=DiscoverySource.OWN_SUBSCRIPTIONS,
        )
    await store(
        database,
        [
            Candidate(pair=(A, B), score=0.9),
            Candidate(pair=(A, C), score=0.7),
            Candidate(pair=(B, C), score=0.6),
            Candidate(pair=(C, D), score=0.5),
        ],
    )
    async with database.session() as session:
        await reject_affiliation(session, A, B, note="one by one")

    async with database.session() as session:
        shown = await count_shown_pending(session)
        rejected = await reject_all(session)

    assert (shown, rejected) == (2, 2)
    async with database.session() as session:
        rows = (
            await session.execute(
                text(
                    "SELECT channel_a, channel_b, decision::text, "
                    "decided_at IS NOT NULL, decision_note "
                    "FROM tg_affiliation_candidates "
                    "ORDER BY channel_a, channel_b"
                )
            )
        ).all()

    assert rows == [
        (A, B, "rejected", True, "one by one"),
        (A, C, "rejected", True, "--reject-all"),
        (B, C, "rejected", True, "--reject-all"),
        (C, D, "pending", False, None),
    ]


async def test_reject_all_with_nothing_shown_writes_nothing(
    database: Database,
) -> None:
    await seed(database, in_scope=False)
    await store(database, [Candidate(pair=(A, B), score=1.4)])

    async with database.session() as session:
        assert await count_shown_pending(session) == 0
        assert await reject_all(session) == 0

    async with database.session() as session:
        rows = await list_candidates(
            session, seeds_only=False, include_decided=True
        )

    assert [row.decision for row in rows] == [AffiliationDecision.PENDING]


async def test_reject_all_note_is_the_operators_when_given(
    database: Database,
) -> None:
    await seed(database)
    await store(database, [Candidate(pair=(A, B), score=0.9)])

    async with database.session() as session:
        await reject_all(session, note="first run, all noise")

    async with database.session() as session:
        note = await session.scalar(
            text("SELECT decision_note FROM tg_affiliation_candidates")
        )

    assert note == "first run, all noise"


async def test_candidates_come_back_ranked_and_bounded(
    database: Database,
) -> None:
    await seed(database)
    await store(
        database,
        [Candidate(pair=(A, B), score=0.4), Candidate(pair=(A, C), score=1.8)],
    )

    async with database.session() as session:
        rows = await list_candidates(session, limit=1)

    assert [row.channel_b for row in rows] == [C]


async def test_a_pair_stored_the_wrong_way_round_is_refused(
    database: Database,
) -> None:
    """The check is what makes the primary key deduplicate an unordered
    pair, so it has to hold against a direct write too."""
    await seed(database)
    run_id = await store(database, [])

    with pytest.raises(IntegrityError):
        async with database.session() as session:
            await session.execute(
                text(
                    "INSERT INTO tg_affiliation_candidates "
                    "(channel_a, channel_b, score, run_id) "
                    "VALUES (:b, :a, 1.0, :run)"
                ),
                {"a": A, "b": B, "run": run_id},
            )


async def test_the_inventory_load_builds_the_family_key(
    database: Database,
) -> None:
    """Detection compares two keys, so every channel needs one — the
    unaffiliated ones answering with themselves."""
    await seed(database)
    async with database.session() as session:
        await confirm_affiliation(session, [A, B])

    async with database.session() as session:
        inventory = await load_inventory(session, edge_kinds=BOTH_KINDS)

    assert inventory.family_of[A] == inventory.family_of[B]
    assert inventory.family_of[C] == C
    assert inventory.known_channels == frozenset({A, B, C})


async def test_the_inventory_load_sees_a_group_of_three(
    database: Database,
) -> None:
    await seed(database)
    async with database.session() as session:
        await confirm_affiliation(session, [A, B, C])

    async with database.session() as session:
        inventory = await load_inventory(session, edge_kinds=BOTH_KINDS)

    assert len(set(inventory.family_of.values())) == 1


async def test_the_inventory_load_keeps_a_username_as_the_platform_stores_it(
    database: Database,
) -> None:
    """A camel-case boundary is read off the spelling, and a title is
    read as it stands: both reach the signals unmoved."""
    await seed(database)
    async with database.session() as session:
        await session.execute(
            text(
                "UPDATE tg_channels SET username = 'MixedCase' WHERE tg_id = :a"
            ),
            {"a": A},
        )

    async with database.session() as session:
        inventory = await load_inventory(session, edge_kinds=BOTH_KINDS)

    assert inventory.usernames[A] == "MixedCase"
    assert inventory.titles[A] == "Example 1001"


async def test_a_description_handle_resolves_against_a_capitalised_username(
    database: Database,
) -> None:
    """The description signal lowercases the stored username where it
    builds its lookup, so a handle read out of a description still
    reaches the channel."""
    await seed(database)
    async with database.session() as session:
        await session.execute(
            text(
                "UPDATE tg_channels SET username = 'MixedCase' WHERE tg_id = :a"
            ),
            {"a": A},
        )
        await session.execute(
            text(
                "INSERT INTO tg_raw_channels (channel_id, payload) "
                "VALUES (:b, :payload)"
            ),
            {"b": B, "payload": '{"full_chat": {"about": "@mixedcase"}}'},
        )

    summary = await run_detection(
        database,
        thresholds=Thresholds(),
        weights=Weights(),
        edge_kinds=BOTH_KINDS,
    )

    assert [
        (row.channel_a, row.channel_b, row.about_direction)
        for row in summary.rows
        if row.about_direction is not None
    ] == [(A, B, "b_to_a")]


async def test_a_channel_with_no_username_is_paired_by_its_title(
    database: Database,
) -> None:
    await seed(database)
    async with database.session() as session:
        await session.execute(
            text("UPDATE tg_channels SET username = NULL WHERE tg_id = :a"),
            {"a": A},
        )

    summary = await run_detection(
        database,
        thresholds=Thresholds(),
        weights=Weights(),
        edge_kinds=BOTH_KINDS,
    )

    assert [
        (row.channel_a, row.channel_b, row.shared_token_field)
        for row in summary.rows
        if row.channel_a == A
    ] == [(A, B, "title"), (A, C, "title")]


async def test_a_pair_with_no_seed_in_it_is_not_shown(
    database: Database,
) -> None:
    """Reviewing two channels neither of which is in scope answers a
    question nobody has asked yet."""
    await seed(database, in_scope=False)
    await store(database, [Candidate(pair=(A, B), score=1.4)])

    async with database.session() as session:
        rows = await list_candidates(session)

    assert rows == []


async def test_one_seed_is_enough_to_show_a_pair(database: Database) -> None:
    await seed(database, in_scope=False)
    await store(database, [Candidate(pair=(A, B), score=1.4)])

    async with database.session() as session:
        await session.execute(
            text("UPDATE tg_channels SET status = 'seed' WHERE tg_id = :a"),
            {"a": A},
        )

    async with database.session() as session:
        rows = await list_candidates(session)

    assert [row.channel_b for row in rows] == [B]


async def test_the_hidden_pair_is_stored_and_reachable(
    database: Database,
) -> None:
    """Hidden from the reading, not dropped from the table: a channel
    accepted next week turns its pair into one worth reviewing without
    anything being recomputed."""
    await seed(database, in_scope=False)
    await store(database, [Candidate(pair=(A, B), score=1.4)])

    async with database.session() as session:
        rows = await list_candidates(session, seeds_only=False)

    assert [row.channel_b for row in rows] == [B]


async def test_a_run_from_before_the_handle_signal_reads_back(
    database: Database,
) -> None:
    """The two named-handle parameters are nullable, and null is the
    honest value for a run that predates the signal.

    Inserted the way such a row exists on disk — without the two columns
    — because a server default would have claimed the run used a
    parameter it never saw.
    """
    await seed(database)
    async with database.session() as session:
        await session.execute(
            text(
                "INSERT INTO tg_affiliation_runs ("
                "min_out_edges, max_share_min, min_token_length, "
                "max_token_channels, min_mutual_edges, edge_kinds, "
                "weight_about, weight_token, weight_share, weight_mutual, "
                "channels_scored, with_description, refs_outside_inventory"
                ") VALUES (20, 0.7, 4, 3, 5, ARRAY['forward'], "
                "1.0, 0.6, 0.8, 0.5, 3, 1, 0)"
            )
        )

    async with database.session() as session:
        run = (
            await session.execute(
                select(AffiliationRun).order_by(AffiliationRun.id)
            )
        ).scalar_one()
        assert run.max_handle_token_channels is None
        assert run.weight_handle is None
        # Nor had it a minimum coverage: the gate is younger still.
        assert run.min_token_coverage is None


async def test_a_lower_handle_cap_clears_the_evidence_it_no_longer_supports(
    database: Database,
) -> None:
    """A signal that stops firing must stop claiming it did — while the
    decision taken on it stays exactly where it was."""
    await seed(database)
    await store(
        database,
        [
            Candidate(
                pair=(A, B),
                score=1.0,
                handle_token="gonzo",
                handle_token_channels=3,
            )
        ],
    )
    async with database.session() as session:
        await confirm_affiliation(session, [A, B])

    await store(
        database,
        [Candidate(pair=(A, B), score=0.0)],
        thresholds=Thresholds(max_handle_token_channels=2),
    )

    async with database.session() as session:
        rows = await list_candidates(session, include_decided=True)
        run = (
            (
                await session.execute(
                    select(AffiliationRun).order_by(AffiliationRun.id.desc())
                )
            )
            .scalars()
            .first()
        )

    assert rows[0].handle_token is None
    assert rows[0].handle_token_channels is None
    assert rows[0].decision is AffiliationDecision.CONFIRMED
    assert run is not None
    assert run.max_handle_token_channels == 2


async def test_a_run_records_the_handle_parameters(
    database: Database,
) -> None:
    await seed(database)
    async with database.session() as session:
        await record_run(
            session,
            a_detection(),
            thresholds=Thresholds(max_handle_token_channels=7),
            weights=Weights(handle=1.5),
            edge_kinds=BOTH_KINDS,
        )

    async with database.session() as session:
        run = (await session.execute(select(AffiliationRun))).scalar_one()

    assert run.max_handle_token_channels == 7
    assert run.weight_handle == 1.5


async def test_a_run_records_the_minimum_coverage_it_ran_under(
    database: Database,
) -> None:
    await seed(database)
    async with database.session() as session:
        await record_run(
            session,
            a_detection(),
            thresholds=Thresholds(min_token_coverage=0.5),
            weights=Weights(),
            edge_kinds=BOTH_KINDS,
        )

    async with database.session() as session:
        run = (await session.execute(select(AffiliationRun))).scalar_one()

    assert run.min_token_coverage == 0.5


# --- a hidden pair no longer proposed is removed ------------------------


async def stored(
    database: Database, *, review_list: bool = False
) -> list[CandidateRow]:
    """Every stored pair with its decision, by pair; with
    ``review_list``, only what the operator's list shows."""
    async with database.session() as session:
        rows = await list_candidates(
            session, seeds_only=review_list, include_decided=True
        )
    return sorted(rows, key=lambda row: (row.channel_a, row.channel_b))


def decided(
    rows: list[CandidateRow],
) -> list[tuple[int, int, AffiliationDecision]]:
    return [(row.channel_a, row.channel_b, row.decision) for row in rows]


async def test_a_hidden_question_nobody_asks_any_more_is_removed(
    database: Database,
) -> None:
    """The run proposes one hidden pair of its own, which stays; no
    signal proposes the stored one, which goes."""
    await seed_named(database)
    await store(database, [Candidate(pair=(C, D), score=0.9)])
    await detect(database)

    assert decided(await stored(database)) == [
        (A, B, AffiliationDecision.PENDING)
    ]


async def test_a_run_that_proposes_nothing_removes_every_hidden_pair(
    database: Database,
) -> None:
    """A run with nothing to propose ends with no hidden question left
    over from older rules."""
    await seed_named(database)
    await store(
        database,
        [Candidate(pair=(C, D), score=0.9), Candidate(pair=(C, E), score=0.8)],
    )
    async with database.session() as session:
        # The one pair the inventory could propose loses its shared
        # token.
        await session.execute(
            text(
                "UPDATE tg_channels SET title = 'Other Name' WHERE tg_id = :a"
            ),
            {"a": A},
        )

    await detect(database)

    assert await stored(database) == []


async def test_a_decided_pair_is_kept(database: Database) -> None:
    """Confirmed or rejected and proposed by nobody: both stay stored,
    with their decision."""
    await seed_named(database)
    await store(
        database,
        [Candidate(pair=(C, D), score=0.9), Candidate(pair=(C, E), score=0.8)],
    )
    async with database.session() as session:
        await confirm_affiliation(session, [C, D])
        await reject_affiliation(session, C, E)
    await detect(database)

    assert decided(await stored(database)) == [
        (A, B, AffiliationDecision.PENDING),
        (C, D, AffiliationDecision.CONFIRMED),
        (C, E, AffiliationDecision.REJECTED),
    ]


async def test_a_shown_pair_is_left_to_the_operator(
    database: Database,
) -> None:
    """A seed on a side keeps a pair no signal proposes on the review
    list, awaiting review."""
    await seed_named(database, seeds=(C,))
    await store(database, [Candidate(pair=(C, D), score=0.9)])
    await detect(database)

    assert decided(await stored(database, review_list=True)) == [
        (C, D, AffiliationDecision.PENDING)
    ]


async def test_a_hidden_pair_still_proposed_is_kept(
    database: Database,
) -> None:
    """Stored by an older run and measured again by this one."""
    await seed_named(database)
    await store(database, [Candidate(pair=(A, B), score=0.1)])
    await detect(database)

    rows = await stored(database)
    assert decided(rows) == [(A, B, AffiliationDecision.PENDING)]
    assert rows[0].score == pytest.approx(Weights().token * 5 / 8)
    assert rows[0].shared_token_field == "title"
