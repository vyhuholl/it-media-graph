"""Storing YouTube runs and candidates.

``test_tg_affiliation_db.py``'s load-bearing property, carried over: a
re-run refreshes the measurement and never the decision, and a pair
hidden for want of a seed is stored anyway so accepting the channel
next week needs no recomputation — while a signal proposes it; one no
signal proposes any more is taken back by the run that left it out.
What is YouTube's own here is the read-time join — the titles and
handles live in the payloads and in no copied column, so a gone payload
must degrade the row to ids and statuses rather than break the reading.
"""

from datetime import UTC, datetime

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, IntegrityError
from ytfakes import channel_id, channel_resource

from itgraph.db.models import (
    AffiliationDecision,
    ChannelStatus,
    YtChannel,
    YtChannelKind,
    YtLang,
    YtTokenField,
)
from itgraph.db.session import Database
from itgraph.db.yt_affiliation import (
    CandidateRow,
    list_candidates,
    load_inventory,
    record_run,
    upsert_candidates,
)
from itgraph.db.yt_channels import (
    confirm_affiliation,
    count_shown_pending,
    create_channels,
    reject_affiliation,
    reject_all,
    store_payloads,
)
from itgraph.yt.affiliation.detect import Candidate, Detection
from itgraph.yt.affiliation.run import run_detection
from itgraph.yt.affiliation.signals import (
    DEFAULT_THRESHOLDS,
    DEFAULT_WEIGHTS,
    Thresholds,
    Weights,
    YtRefDirection,
    ordered,
)

A = channel_id(1)
B = channel_id(2)
C = channel_id(3)
D = channel_id(4)
E = channel_id(5)

# Five channels whose handles are fused words no other shares; the first
# two titles share a token, and no other pair does.
NAMED = {
    A: "Fakey One",
    B: "Fakey Two",
    C: "Kindred Hub",
    D: "Lonely Words",
    E: "Quiet Notes",
}

# Two ids whose two orders disagree: code points rank the uppercase B
# of UCB… before the lowercase a of UCa…, a linguistic collation — the
# working database's en_US.utf8 — ranks a before B, the other way
# round. About a fifth of all pairs of real ids disagree like this,
# which is why the pair-order comparison and the family key are
# collated to bytes.
DIVERGENT_LOWER = "UCa" + "x" * 20 + "1"
DIVERGENT_UPPER = "UCB" + "x" * 20 + "2"


def payload(number: int, *, handle: str | None = None) -> dict[str, object]:
    return channel_resource(number, handle=handle or f"example{number}")


async def seed(database: Database, *, in_scope: bool = True) -> None:
    """Three channels, seeds by default, with the payloads detection reads.

    The listing hides a pair in which neither channel is a seed, for the
    same reason as Telegram's fixture: an unreviewed candidate list
    would be invisible to the assertions below for a reason that has
    nothing to do with what is being tested.
    """
    async with database.session() as session:
        await create_channels(session, [A, B, C])
        await store_payloads(
            session,
            {
                channel: payload(number)
                for number, channel in enumerate((A, B, C), 1)
            },
            fetched_at=datetime.now(UTC),
        )
        if in_scope:
            # A seed is labelled, the inventory's check insists on it.
            for channel in (A, B, C):
                record = await session.get(YtChannel, channel)
                assert record is not None
                record.status = ChannelStatus.SEED
                record.kind = YtChannelKind.PERSONAL
                record.lang = YtLang.EN


async def seed_named(
    database: Database, *, seeds: tuple[str, ...] = ()
) -> None:
    """The named channels, each with a fused handle of its own, none in
    scope unless ``seeds`` names it."""
    async with database.session() as session:
        await create_channels(session, list(NAMED))
        await store_payloads(
            session,
            {
                channel: channel_resource(
                    number, handle=f"channel{number}", title=title
                )
                for number, (channel, title) in enumerate(NAMED.items(), 1)
            },
            fetched_at=datetime.now(UTC),
        )
        # A seed is labelled, the inventory's check insists on it.
        for channel in seeds:
            record = await session.get(YtChannel, channel)
            assert record is not None
            record.status = ChannelStatus.SEED
            record.kind = YtChannelKind.PERSONAL
            record.lang = YtLang.EN


async def detect(database: Database) -> None:
    """A run over the stored payloads, on the defaults."""
    await run_detection(
        database, thresholds=DEFAULT_THRESHOLDS, weights=DEFAULT_WEIGHTS
    )


def a_detection(refs_outside: int = 0) -> Detection:
    return Detection(
        candidates=[],
        channels_scored=3,
        with_payload=3,
        with_description=3,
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
            a_detection(refs_outside=37),
            thresholds=Thresholds(
                max_corroborated_channels=45, min_token_coverage=0.55
            ),
            weights=Weights(group=1.5),
        )

    async with database.session() as session:
        row = (
            await session.execute(
                text(
                    "SELECT min_token_length, max_token_channels, "
                    "max_corroborated_channels, min_token_coverage, "
                    "weight_reference, weight_group, weight_token, "
                    "channels_scored, with_payload, with_description, "
                    "refs_outside_inventory FROM yt_affiliation_runs"
                )
            )
        ).one()

    assert row == (4, 3, 45, 0.55, 1.0, 1.5, 0.6, 3, 3, 3, 37)


async def test_a_run_from_before_the_gate_reads_back(
    database: Database,
) -> None:
    """`min_token_coverage` is nullable, and null is the honest value for
    a run that predates the gate — inserted the way such a row exists on
    disk, without the column."""
    await seed(database)
    async with database.session() as session:
        await session.execute(
            text(
                "INSERT INTO yt_affiliation_runs (min_token_length, "
                "max_token_channels, max_corroborated_channels, "
                "weight_reference, weight_group, weight_token, "
                "channels_scored, with_payload, with_description, "
                "refs_outside_inventory) "
                "VALUES (4, 3, 50, 1.0, 1.0, 0.6, 3, 3, 3, 0)"
            )
        )

    async with database.session() as session:
        coverage = await session.scalar(
            text("SELECT min_token_coverage FROM yt_affiliation_runs")
        )

    assert coverage is None


async def test_a_run_leaves_the_payloads_it_read_alone(
    database: Database,
) -> None:
    """What YouTube said is the one thing detection may never touch:
    every input was collected by a refresh, and a refresh is the only
    writer the raw layer has."""
    await seed(database)
    async with database.session() as session:
        before = (
            await session.execute(
                text(
                    "SELECT channel_id, payload FROM yt_raw_channels ORDER BY 1"
                )
            )
        ).all()

    await run_detection(
        database, thresholds=DEFAULT_THRESHOLDS, weights=DEFAULT_WEIGHTS
    )

    async with database.session() as session:
        after = (
            await session.execute(
                text(
                    "SELECT channel_id, payload FROM yt_raw_channels ORDER BY 1"
                )
            )
        ).all()
        # The run did work over those payloads, so the comparison below
        # is of a run that read something, not of one that looked at
        # an empty table.
        proposed = await session.scalar(
            text("SELECT count(*) FROM yt_affiliation_candidates")
        )

    assert after == before
    assert proposed == 3


async def test_a_candidate_is_stored_with_its_evidence(
    database: Database,
) -> None:
    await seed(database)
    await store(
        database,
        [
            Candidate(
                pair=ordered(A, B),
                score=1.4,
                ref_direction=YtRefDirection.MUTUAL,
                shared_token="gonzo",
                shared_token_channels=2,
                shared_token_field=YtTokenField.HANDLE,
                shared_token_shared=1,
                shared_token_coverage=5 / 7,
            )
        ],
    )

    async with database.session() as session:
        rows = await list_candidates(session)

    assert len(rows) == 1
    assert rows[0].channel_a == A
    assert rows[0].ref_direction == "mutual"
    assert rows[0].shared_token == "gonzo"
    assert rows[0].shared_token_field == "handle"
    assert rows[0].shared_token_shared == 1
    assert rows[0].shared_token_coverage == pytest.approx(5 / 7)
    # Title and handle joined from the payload at read time, stored nowhere.
    assert rows[0].title_a == "Fake Channel 1"
    assert rows[0].handle_a == "example1"
    assert rows[0].status_a.value == "seed"


async def test_a_candidate_whose_payload_is_gone_prints_ids(
    database: Database,
) -> None:
    """The record and the review stay; only what YouTube said leaves."""
    await seed(database)
    await store(database, [Candidate(pair=ordered(A, B), score=1.4)])

    async with database.session() as session:
        await session.execute(text("DELETE FROM yt_raw_channels"))
        rows = await list_candidates(session)

    assert len(rows) == 1
    assert rows[0].title_a is None
    assert rows[0].handle_a is None
    assert rows[0].status_a.value == "seed"


async def test_a_second_identical_run_writes_no_second_row(
    database: Database,
) -> None:
    await seed(database)
    candidate = Candidate(pair=ordered(A, B), score=1.4, shared_token="gonzo")
    await store(database, [candidate])
    second_run = await store(database, [candidate])

    async with database.session() as session:
        rows = await list_candidates(session)
        run_id = (
            await session.execute(
                text("SELECT run_id FROM yt_affiliation_candidates")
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
                pair=ordered(A, B),
                score=1.0,
                corroborated_token="google",
                corroborated_token_channels=28,
            )
        ],
    )
    await store(
        database,
        [Candidate(pair=ordered(A, B), score=1.9, shared_token="gonzo")],
    )

    async with database.session() as session:
        rows = await list_candidates(session)

    assert rows[0].score == 1.9
    assert rows[0].shared_token == "gonzo"
    # The group no longer fires under the new thresholds, so it must stop
    # claiming it did.
    assert rows[0].corroborated_token is None
    assert rows[0].corroborated_token_channels is None


async def test_a_recorded_decision_survives_a_rerun(
    database: Database,
) -> None:
    await seed(database)
    await store(database, [Candidate(pair=ordered(A, B), score=0.4)])

    async with database.session() as session:
        await session.execute(
            text(
                "UPDATE yt_affiliation_candidates SET decision = 'confirmed', "
                "decided_at = :now, decision_note = 'same owner'"
            ),
            {"now": datetime.now(UTC)},
        )

    await store(database, [Candidate(pair=ordered(A, B), score=1.9)])

    async with database.session() as session:
        row = (
            await session.execute(
                text(
                    "SELECT decision::text, decision_note, score "
                    "FROM yt_affiliation_candidates"
                )
            )
        ).one()

    assert row == ("confirmed", "same owner", 1.9)


async def test_a_decided_pair_leaves_the_review_list_but_stays_readable(
    database: Database,
) -> None:
    await seed(database)
    await store(
        database,
        [
            Candidate(pair=ordered(A, B), score=0.9),
            Candidate(pair=ordered(A, C), score=0.5),
        ],
    )

    async with database.session() as session:
        await session.execute(
            text(
                "UPDATE yt_affiliation_candidates SET decision = 'rejected', "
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
        await create_channels(session, [D])
        # A and B into scope, C and D left outside it.
        for channel in (A, B):
            record = await session.get(YtChannel, channel)
            assert record is not None
            record.status = ChannelStatus.SEED
            record.kind = YtChannelKind.PERSONAL
            record.lang = YtLang.EN
    await store(
        database,
        [
            Candidate(pair=ordered(A, B), score=0.9),
            Candidate(pair=ordered(A, C), score=0.7),
            Candidate(pair=ordered(B, C), score=0.6),
            Candidate(pair=ordered(C, D), score=0.5),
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
                    "FROM yt_affiliation_candidates "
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
    await store(database, [Candidate(pair=ordered(A, B), score=1.4)])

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
    await store(database, [Candidate(pair=ordered(A, B), score=0.9)])

    async with database.session() as session:
        await reject_all(session, note="first run, all noise")

    async with database.session() as session:
        note = await session.scalar(
            text("SELECT decision_note FROM yt_affiliation_candidates")
        )

    assert note == "first run, all noise"


async def test_candidates_come_back_ranked_and_bounded(
    database: Database,
) -> None:
    await seed(database)
    await store(
        database,
        [
            Candidate(pair=ordered(A, B), score=0.4),
            Candidate(pair=ordered(A, C), score=1.8),
        ],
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
                    "INSERT INTO yt_affiliation_candidates "
                    "(channel_a, channel_b, score, run_id) "
                    "VALUES (:b, :a, 1.0, :run)"
                ),
                {"a": A, "b": B, "run": run_id},
            )


async def test_a_pair_the_locale_orders_the_other_way_is_stored(
    database: Database,
) -> None:
    """The stored order is Python's code-point order, whatever the
    database's collation makes of it.

    `ordered()` compares code points, so it stores UCB… before UCa… —
    and under a linguistic collation that pair reads as the wrong way
    round. The first production run of `yt affiliates` died on exactly
    this: one bulk insert of hundreds of pairs, one disagreement with
    the en_US.utf8 database, the whole run rolled back. On a database
    whose locale is a linguistic collation — production's, and the
    compose and CI instances match it — this test fails without the
    collation; on a byte-order locale it passes either way, which is
    what the introspection below is for.
    """
    async with database.session() as session:
        await create_channels(session, [DIVERGENT_LOWER, DIVERGENT_UPPER])

    await store(
        database,
        [Candidate(pair=ordered(DIVERGENT_UPPER, DIVERGENT_LOWER), score=1.0)],
    )

    async with database.session() as session:
        rows = await list_candidates(session, seeds_only=False)

    assert [(row.channel_a, row.channel_b) for row in rows] == [
        (DIVERGENT_UPPER, DIVERGENT_LOWER)
    ]


async def test_the_pair_order_comparisons_are_collated_to_bytes(
    database: Database,
) -> None:
    """The constraint and the family key say their collation out loud.

    A behaviour test only bites where the database locale is a
    linguistic collation; this one reads what was built, and bites on
    every locale. The view is named too because a view keeps the
    collation it was created with — recreating it under a different
    default says nothing to the reader that relies on its keys being
    the code-point-smallest id, the order every Python reader sorts
    ids by.
    """
    async with database.session() as session:
        constraint = await session.scalar(
            text(
                "SELECT pg_get_constraintdef(oid) FROM pg_constraint "
                "WHERE conrelid = 'yt_affiliation_candidates'::regclass "
                "AND conname = "
                "'ck_yt_affiliation_candidates_pair_is_ordered'"
            )
        )
        view = await session.scalar(
            text("SELECT pg_get_viewdef('yt_channel_families'::regclass)")
        )

    assert constraint is not None and 'COLLATE "C"' in constraint
    assert view is not None and 'COLLATE "C"' in view


async def test_the_inventory_load_builds_the_family_key(
    database: Database,
) -> None:
    """Detection compares two keys, so every channel needs one — the
    unaffiliated ones answering with themselves."""
    await seed(database)
    async with database.session() as session:
        await confirm_affiliation(session, [A, B])

    async with database.session() as session:
        inventory = await load_inventory(session)

    assert inventory.family_of[A] == inventory.family_of[B]
    assert inventory.family_of[C] == C
    assert inventory.known_channels == frozenset({A, B, C})
    assert inventory.titles[A] == "Fake Channel 1"
    assert inventory.descriptions[B] == "An invented channel for tests."
    assert inventory.handles["example1"] == frozenset({A})


async def test_the_inventory_load_reads_a_handle_both_ways(
    database: Database,
) -> None:
    """As the platform stores it, for the shared token signal, which
    reads a camel-case boundary off the spelling; and lowercased, for the
    lookup a reference in a description resolves through."""
    await seed(database)
    async with database.session() as session:
        await store_payloads(
            session,
            {A: channel_resource(1, handle="MixedCase")},
            fetched_at=datetime.now(UTC),
        )

    async with database.session() as session:
        inventory = await load_inventory(session)

    assert inventory.channel_handles[A] == "MixedCase"
    assert inventory.handles["mixedcase"] == frozenset({A})
    assert inventory.channel_handles[B] == "example2"


async def test_a_channel_whose_payload_carries_a_handle_is_paired_by_it(
    database: Database,
) -> None:
    """Two handles sharing a token, and titles that share nothing."""
    await seed(database)
    async with database.session() as session:
        await store_payloads(
            session,
            {
                A: channel_resource(1, handle="fakey_one", title="Alpha One"),
                B: channel_resource(2, handle="fakey_two", title="Beta Two"),
            },
            fetched_at=datetime.now(UTC),
        )

    summary = await run_detection(
        database, thresholds=DEFAULT_THRESHOLDS, weights=DEFAULT_WEIGHTS
    )

    assert [
        (
            row.channel_a,
            row.channel_b,
            row.shared_token,
            row.shared_token_field,
        )
        for row in summary.rows
        if row.channel_b == B
    ] == [(A, B, "fakey", "handle")]


async def test_a_channel_with_no_payload_shares_no_token(
    database: Database,
) -> None:
    """Its record stays and nothing of it is left to share: the pairs it
    stood in are not proposed, and the pair of the two channels with
    payloads still is."""
    await seed(database)
    async with database.session() as session:
        await session.execute(
            text("DELETE FROM yt_raw_channels WHERE channel_id = :c"), {"c": C}
        )

    summary = await run_detection(
        database, thresholds=DEFAULT_THRESHOLDS, weights=DEFAULT_WEIGHTS
    )

    assert summary.proposed == 1
    assert [(row.channel_a, row.channel_b) for row in summary.rows] == [(A, B)]


async def test_a_pair_with_no_seed_in_it_is_not_shown(
    database: Database,
) -> None:
    """Reviewing two channels neither of which is in scope answers a
    question nobody has asked yet."""
    await seed(database, in_scope=False)
    await store(database, [Candidate(pair=ordered(A, B), score=1.4)])

    async with database.session() as session:
        rows = await list_candidates(session)

    assert rows == []


async def test_one_seed_is_enough_to_show_a_pair(database: Database) -> None:
    await seed(database, in_scope=False)
    await store(database, [Candidate(pair=ordered(A, B), score=1.4)])

    async with database.session() as session:
        record = await session.get(YtChannel, A)
        assert record is not None
        record.status = ChannelStatus.SEED
        record.kind = YtChannelKind.PERSONAL
        record.lang = YtLang.EN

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
    await store(database, [Candidate(pair=ordered(A, B), score=1.4)])

    async with database.session() as session:
        rows = await list_candidates(session, seeds_only=False)

    assert [row.channel_b for row in rows] == [B]


async def test_a_row_decided_before_the_gate_keeps_its_nulls(
    database: Database,
) -> None:
    """The three columns are the gate's. A row measured before it keeps
    its token and its carrier count with nothing in them, which the
    check allows; inserted the way such a row exists on disk."""
    await seed(database)
    run_id = await store(database, [])
    async with database.session() as session:
        await session.execute(
            text(
                "INSERT INTO yt_affiliation_candidates "
                "(channel_a, channel_b, score, run_id, shared_token, "
                "shared_token_channels, decision, decided_at) "
                "VALUES (:a, :b, 0.6, :run, 'fake', 2, 'rejected', now())"
            ),
            {"a": A, "b": B, "run": run_id},
        )

    async with database.session() as session:
        rows = await list_candidates(session, include_decided=True)

    assert (rows[0].shared_token, rows[0].shared_token_channels) == ("fake", 2)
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
        ("'fake'", "'title'", "NULL", "0.5"),
        # A count, and a share.
        ("'fake'", "'title'", "0", "0.5"),
        ("'fake'", "'title'", "1", "1.5"),
        ("'fake'", "'title'", "1", "0"),
        # A field YouTube's channels have no name in: the enum refuses
        # it, the check the rest.
        ("'fake'", "'username'", "1", "0.5"),
    ],
)
async def test_shared_token_evidence_that_breaks_its_rules_is_refused(
    database: Database, evidence: tuple[str, str, str, str]
) -> None:
    """The check and the enum hold a row written by hand to what the
    signal writes: the token, its field, the count and the coverage."""
    await seed(database)
    run_id = await store(database, [])

    with pytest.raises(DBAPIError):
        async with database.session() as session:
            await session.execute(
                text(
                    "INSERT INTO yt_affiliation_candidates "
                    "(channel_a, channel_b, score, run_id, shared_token, "
                    "shared_token_field, shared_token_shared, "
                    "shared_token_coverage) "
                    f"VALUES (:a, :b, 1.0, :run, {', '.join(evidence)})"
                ),
                {"a": A, "b": B, "run": run_id},
            )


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
) -> list[tuple[str, str, AffiliationDecision]]:
    return [(row.channel_a, row.channel_b, row.decision) for row in rows]


async def test_a_hidden_question_nobody_asks_any_more_is_removed(
    database: Database,
) -> None:
    """The run proposes one hidden pair of its own, which stays; no
    signal proposes the stored one, which goes."""
    await seed_named(database)
    await store(database, [Candidate(pair=ordered(C, D), score=0.9)])
    await detect(database)

    assert decided(await stored(database)) == [
        (*ordered(A, B), AffiliationDecision.PENDING)
    ]


async def test_a_run_that_proposes_nothing_removes_every_hidden_pair(
    database: Database,
) -> None:
    await seed_named(database)
    await store(
        database,
        [
            Candidate(pair=ordered(C, D), score=0.9),
            Candidate(pair=ordered(C, E), score=0.8),
        ],
    )
    async with database.session() as session:
        # The one pair the payloads could propose loses its shared token.
        await store_payloads(
            session,
            {A: channel_resource(1, handle="channel1", title="Other Name")},
            fetched_at=datetime.now(UTC),
        )

    await detect(database)

    assert await stored(database) == []


async def test_a_decided_pair_is_kept(database: Database) -> None:
    """Confirmed or rejected and proposed by nobody: both stay stored,
    with their decision."""
    await seed_named(database)
    await store(
        database,
        [
            Candidate(pair=ordered(C, D), score=0.9),
            Candidate(pair=ordered(C, E), score=0.8),
        ],
    )
    async with database.session() as session:
        await confirm_affiliation(session, [*ordered(C, D)])
        await reject_affiliation(session, *ordered(C, E))
    await detect(database)

    assert decided(await stored(database)) == [
        (*ordered(A, B), AffiliationDecision.PENDING),
        (*ordered(C, D), AffiliationDecision.CONFIRMED),
        (*ordered(C, E), AffiliationDecision.REJECTED),
    ]


async def test_a_shown_pair_is_left_to_the_operator(
    database: Database,
) -> None:
    """A seed on a side keeps a pair no signal proposes on the review
    list, awaiting review."""
    await seed_named(database, seeds=(C,))
    await store(database, [Candidate(pair=ordered(C, D), score=0.9)])
    await detect(database)

    assert decided(await stored(database, review_list=True)) == [
        (*ordered(C, D), AffiliationDecision.PENDING)
    ]


async def test_a_hidden_pair_still_proposed_is_kept(
    database: Database,
) -> None:
    """Stored by an older run and measured again by this one."""
    await seed_named(database)
    await store(database, [Candidate(pair=ordered(A, B), score=0.1)])
    await detect(database)

    rows = await stored(database)
    assert decided(rows) == [(*ordered(A, B), AffiliationDecision.PENDING)]
    assert rows[0].score == pytest.approx(DEFAULT_WEIGHTS.token * 5 / 8)
    assert rows[0].shared_token_field == "title"
