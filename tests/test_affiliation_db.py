"""Storing the runs and the pairs across the platforms.

Both platforms' load-bearing properties, carried over: a re-run refreshes
the measurement and never the decision; a pair hidden for want of a seed
is stored anyway while a signal proposes it, and one no signal proposes
any more is taken back by the run that left it out. The pairs' own: a
YouTube side the inventory does not hold — a row with no record to join,
still listed by its id, still rejected in bulk, given a record by a
confirmation alone — and one family over the three tables, which a
confirmation joins and a withdrawal parts.

What a whole run stores, shows and refuses to write is
`test_affiliation_run.py`'s; here it is each function's own statement.

Every channel, post, id and handle is invented.
"""

import re
from typing import Any

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from tglinks import tg_channel
from xplat import (
    CANDIDATE,
    NOW,
    OUTSIDE,
    SEED,
    X1,
    X2,
    X3,
    A,
    B,
    C,
    a_detection,
    a_payload,
    a_video,
    discussion_chat,
    proposed,
    records,
    store,
    stored,
    youtube,
)

from itgraph.affiliation.signals import Thresholds, Weights
from itgraph.db.affiliation import (
    VIDEO_PREFILTER,
    CandidateRow,
    confirm_affiliation,
    count_shown_pending,
    list_candidates,
    load_inventory,
    one_family,
    record_run,
    reject_affiliation,
    reject_all,
    unified_family_keys,
    upsert_candidates,
    withdraw_affiliation,
)
from itgraph.db.models import (
    AffiliationDecision,
    ChannelStatus,
    CrossAffiliationCandidate,
    CrossAffiliationOffer,
    DescriptionDirection,
    LinkPlace,
    RawChannel,
    TokenField,
    YtDiscoverySource,
    YtRawChannelLink,
)
from itgraph.db.session import Database
from itgraph.db.tg_channels import confirm_affiliation as confirm_telegram
from itgraph.db.yt_channels import (
    confirm_affiliation as confirm_youtube,
)
from itgraph.derive.tg_references import extract_text_links


async def listed(database: Database, **options: Any) -> list[CandidateRow]:
    async with database.session() as session:
        return await list_candidates(session, **options)


# --- a run and its evidence ------------------------------------------


async def test_a_run_records_its_parameters_and_coverage(
    database: Database,
) -> None:
    async with database.session() as session:
        await record_run(
            session,
            a_detection(),
            thresholds=Thresholds(
                min_token_coverage=0.55,
                min_link_posts=12,
                min_link_share=0.75,
                min_videos=6,
            ),
            weights=Weights(description=1.5, videos=0.2),
        )

    async with database.session() as session:
        row = (
            await session.execute(
                text(
                    "SELECT min_token_length, max_token_channels, "
                    "min_token_coverage, min_link_posts, min_link_days, "
                    "min_link_share, min_videos, weight_description, "
                    "weight_same_handle, weight_title, weight_token, "
                    "weight_links, weight_videos, tg_channels, "
                    "tg_with_description, yt_channels, yt_with_payload, "
                    "yt_with_description, posts_linking, "
                    "posts_naming_no_channel, refs_outside_inventory, "
                    "videos_read FROM affiliation_runs"
                )
            )
        ).one()

    assert row == (
        4,
        3,
        0.55,
        12,
        10,
        0.75,
        6,
        1.5,
        1.0,
        1.0,
        0.6,
        0.8,
        0.2,
        4,
        1,
        4,
        4,
        1,
        0,
        0,
        0,
        0,
    )


async def test_evidence_outlives_the_run_and_names_its_parameters(
    database: Database,
) -> None:
    """Read back without re-running detection: which signals fired, what
    they measured, and under which thresholds."""
    await tg_channel(database, A)
    await youtube(database, (X1, SEED))
    first = await store(
        database,
        [
            proposed(
                (A, X1),
                1.0 + 0.6 + 0.8,
                description_direction=DescriptionDirection.MUTUAL,
                youtube_link_place=LinkPlace.BOTH,
                shared_token="fakey",
                shared_token_field=TokenField.TITLE,
                shared_token_shared=2,
                shared_token_coverage=0.5,
                shared_token_tg_channels=1,
                shared_token_yt_channels=2,
                link_posts=12,
                link_days=11,
                link_share=0.8,
            )
        ],
    )
    # A later run, under other thresholds, with the description and the
    # token signals no longer firing.
    second = await store(
        database,
        [proposed((A, X1), 0.8, link_posts=12, link_days=11, link_share=0.8)],
        Thresholds(min_link_share=0.9),
    )

    (row,) = await listed(database)
    assert (row.tg_channel_id, row.yt_channel_id) == (A, X1)
    assert row.score == 0.8
    assert (
        row.description_direction,
        row.youtube_link_place,
        row.same_handle,
        row.same_title,
        row.shared_token,
    ) == (None, None, None, None, None)
    assert (row.link_posts, row.link_days, row.link_share) == (12, 11, 0.8)

    async with database.session() as session:
        runs = (
            await session.execute(
                text(
                    "SELECT r.min_link_share, r.min_link_posts"
                    " FROM affiliation_candidates AS c"
                    " JOIN affiliation_runs AS r ON r.id = c.run_id"
                )
            )
        ).all()
    assert runs == [(0.9, 10)]
    assert first != second


async def test_a_re_run_refreshes_the_measurement_and_never_the_decision(
    database: Database,
) -> None:
    await tg_channel(database, A)
    await youtube(database, (X1, SEED))
    await youtube(database, (X2, SEED))
    await store(
        database,
        [proposed((A, X1), 1.0, same_handle=True), proposed((A, X2), 0.6)],
        remove=False,
    )
    async with database.session() as session:
        await confirm_affiliation(session, (A, X1), note="known to me")
        await reject_affiliation(session, (A, X2), note="not it")
    async with database.session() as session:
        decided = (
            await session.execute(
                text(
                    "SELECT decision::text, decided_at, decision_note"
                    " FROM affiliation_candidates ORDER BY yt_channel_id"
                )
            )
        ).all()

    await store(
        database,
        [proposed((A, X1), 0.4), proposed((A, X2), 0.9)],
        remove=False,
    )

    async with database.session() as session:
        rows = (
            await session.execute(
                text(
                    "SELECT yt_channel_id, score, same_handle, decision::text,"
                    " decided_at, decision_note FROM affiliation_candidates"
                    " ORDER BY yt_channel_id"
                )
            )
        ).all()
    assert [(row.score, row.same_handle) for row in rows] == [
        (0.4, None),
        (0.9, None),
    ]
    assert [
        (row.decision, row.decided_at, row.decision_note) for row in rows
    ] == [(decided, at, note) for decided, at, note in decided]


# --- what a run takes back -------------------------------------------


async def test_a_hidden_question_nobody_asks_any_more_is_removed(
    database: Database,
) -> None:
    """And a decided pair, a shown one and a hidden one still proposed
    all stay."""
    await tg_channel(database, A)
    await tg_channel(database, B, status=CANDIDATE)
    await tg_channel(database, C, status=CANDIDATE)
    await youtube(database, (X1, SEED))
    await youtube(database, (X2, CANDIDATE), (X3, CANDIDATE))
    async with database.session() as session:
        # A decided hidden pair: no run ever needs to propose it again.
        await reject_affiliation(session, (C, X3))

    await store(
        database,
        [
            proposed((B, X2)),  # hidden, and the next run leaves it out
            proposed((B, X3)),  # hidden, and the next run proposes it
            proposed((A, X2)),  # shown: a seed on the Telegram side
        ],
        remove=False,
    )
    # The next run proposes one pair of the three.
    await store(database, [proposed((B, X3), 0.9)])

    assert await stored(database) == {
        (B, X3): "pending",
        (A, X2): "pending",
        (C, X3): "rejected",
    }


async def test_a_pair_naming_a_channel_the_inventory_does_not_hold_is_stored_by_its_id(
    database: Database,
) -> None:
    """No record to join, and still a row: hidden when neither side is a
    seed, shown by its id when the Telegram side is one, and rejected in
    bulk like any other."""
    await tg_channel(database, A)
    await tg_channel(database, B, status=CANDIDATE)
    await store(database, [proposed((B, OUTSIDE))], remove=False)

    assert await stored(database) == {(B, OUTSIDE): "pending"}
    assert await records(database) == {}

    # Hidden — a channel with no record is no seed — and a run proposing
    # nothing takes it back like any other hidden pair.
    await store(database, [])
    assert await stored(database) == {}

    await store(database, [proposed((A, OUTSIDE), 0.7)], remove=False)
    rows = await listed(database)
    assert [(row.tg_channel_id, row.yt_channel_id) for row in rows] == [
        (A, OUTSIDE)
    ]
    # The row holds the channel's id, and no name: a title, a handle and a
    # status all come from a record, and it has none.
    assert (rows[0].title_yt, rows[0].handle_yt, rows[0].status_yt) == (
        None,
        None,
        None,
    )
    assert (rows[0].username_tg, rows[0].status_tg) == ("fake_tg_1001", SEED)

    async with database.session() as session:
        assert await count_shown_pending(session) == 1
        assert await reject_all(session) == 1
    assert await stored(database) == {(A, OUTSIDE): "rejected"}
    # A rejection creates no record either.
    assert await records(database) == {}


async def test_an_id_that_is_not_a_channel_s_is_refused(
    database: Database,
) -> None:
    """A pair may name a channel the inventory does not hold; it still
    names a channel, by an id of YouTube's shape."""
    await tg_channel(database, A)
    async with database.session() as session:
        with pytest.raises(IntegrityError, match="id_shape"):
            await upsert_candidates(
                session, [proposed((A, "@fake_podcast"))], run_id=1
            )


# --- one family over three tables ------------------------------------


async def _two_families(database: Database) -> None:
    """A Telegram family of two and a YouTube family of three."""
    await tg_channel(database, A)
    await tg_channel(database, B)
    await youtube(database, *((channel, SEED) for channel in (X1, X2, X3)))
    async with database.session() as session:
        await confirm_telegram(session, [A, B])
        await confirm_youtube(session, [X1, X2, X3])


async def _keys(database: Database) -> dict[str, str]:
    async with database.session() as session:
        return await unified_family_keys(session)


async def _already_one(database: Database) -> set[tuple[int, str]]:
    """The stored pairs whose channels are one family through any of the
    three tables."""
    async with database.session() as session:
        rows = await session.execute(
            select(
                CrossAffiliationCandidate.tg_channel_id,
                CrossAffiliationCandidate.yt_channel_id,
            ).where(
                one_family(
                    CrossAffiliationCandidate.tg_channel_id,
                    CrossAffiliationCandidate.yt_channel_id,
                )
            )
        )
    return set(rows.tuples().all())


async def test_two_families_become_one(database: Database) -> None:
    await _two_families(database)
    # A pair no statement ever joined: B is of one family on Telegram, X3
    # of another on YouTube.
    await store(database, [proposed((B, X3))], remove=False)
    assert len(set((await _keys(database)).values())) == 2
    assert await _already_one(database) == set()

    async with database.session() as session:
        await confirm_affiliation(session, (A, X1))

    keys = await _keys(database)
    # The family of any of the five channels names all five.
    assert {
        channel
        for channel, family in keys.items()
        if family == keys[f"tg:{A}"]
    } == {f"tg:{A}", f"tg:{B}", f"yt:{X1}", f"yt:{X2}", f"yt:{X3}"}
    # And the pair that no statement joined has nothing left to decide.
    assert await _already_one(database) == {(A, X1), (B, X3)}


async def test_the_pair_withdrawn(database: Database) -> None:
    await _two_families(database)
    async with database.session() as session:
        await confirm_affiliation(session, (A, X1), note="by hand")
        session.add(
            CrossAffiliationOffer(tg_channel_id=A, yt_channel_id=X1, score=0.9)
        )
    assert len(set((await _keys(database)).values())) == 1

    async with database.session() as session:
        await withdraw_affiliation(session, (A, X1))

    keys = await _keys(database)
    # The Telegram channels and the YouTube channels are two families
    # again.
    assert keys[f"tg:{A}"] == keys[f"tg:{B}"]
    assert keys[f"yt:{X1}"] == keys[f"yt:{X2}"] == keys[f"yt:{X3}"]
    assert keys[f"tg:{A}"] != keys[f"yt:{X1}"]
    async with database.session() as session:
        row = (
            await session.execute(
                text(
                    "SELECT c.decision::text, c.decided_at, c.decision_note,"
                    " o.withdrawn_at FROM affiliation_candidates AS c"
                    " LEFT JOIN affiliation_offers AS o"
                    "  ON o.tg_channel_id = c.tg_channel_id"
                    " AND o.yt_channel_id = c.yt_channel_id"
                )
            )
        ).one()
    # Back to awaiting review, its note gone; the offer withdrawn.
    assert row[:3] == ("pending", None, None)
    assert row.withdrawn_at is not None
    # No other confirmed pair is touched: Telegram's one and YouTube's
    # three are as they were.
    async with database.session() as session:
        others = (
            await session.execute(
                text(
                    "SELECT (SELECT count(*) FROM tg_affiliation_candidates"
                    " WHERE decision = 'confirmed'),"
                    " (SELECT count(*) FROM yt_affiliation_candidates"
                    " WHERE decision = 'confirmed')"
                )
            )
        ).one()
    assert tuple(others) == (1, 3)
    assert await _already_one(database) == set()


# --- what a confirmation creates -------------------------------------


async def test_a_confirmation_creates_the_missing_record(
    database: Database,
) -> None:
    await tg_channel(database, A)

    async with database.session() as session:
        await confirm_affiliation(session, (A, OUTSIDE))

    assert await records(database) == {
        OUTSIDE: (CANDIDATE, YtDiscoverySource.AFFILIATION.value)
    }
    async with database.session() as session:
        row = (
            await session.execute(
                text(
                    "SELECT decision::text, decided_at IS NOT NULL"
                    " FROM affiliation_candidates"
                )
            )
        ).one()
    assert row == ("confirmed", True)


async def test_a_confirmation_leaves_an_existing_record_as_it_is(
    database: Database,
) -> None:
    await tg_channel(database, A)
    await youtube(database, (X1, ChannelStatus.MAYBE))

    async with database.session() as session:
        await confirm_affiliation(session, (A, X1))

    assert (await records(database))[X1] == (
        ChannelStatus.MAYBE,
        YtDiscoverySource.MANUAL.value,
    )
    assert (await stored(database))[
        (A, X1)
    ] == AffiliationDecision.CONFIRMED.value


async def test_a_rejected_pair_creates_nothing(database: Database) -> None:
    await tg_channel(database, A)

    async with database.session() as session:
        await reject_affiliation(session, (A, OUTSIDE))

    assert await records(database) == {}
    assert await stored(database) == {(A, OUTSIDE): "rejected"}


async def test_a_confirmation_of_a_telegram_channel_the_inventory_does_not_hold_is_refused(
    database: Database,
) -> None:
    """The row hangs on the Telegram channel's id, and nothing creates
    it: refused by name, and nothing written."""
    async with database.session() as session:
        with pytest.raises(ValueError, match=str(C)):
            await confirm_affiliation(session, (C, X1))

    assert await stored(database) == {}
    assert await records(database) == {}


# --- what is loaded --------------------------------------------------


async def test_the_loader_reads_what_is_stored_and_only_that(
    database: Database,
) -> None:
    await tg_channel(database, A)
    await discussion_chat(database, parent=A, tg_id=B, username="fake_tg_1002")
    await youtube(
        database,
        (X1, SEED),
        payloads={
            X1: a_payload(
                1,
                handle="fakepodcast",
                title="Fake Podcast",
                description="Our channel: t.me/fake_tg_1001",
            )
        },
    )
    async with database.session() as session:
        await confirm_affiliation(session, (A, X1))
        session.add(
            RawChannel(
                channel_id=A,
                payload={"full_chat": {"about": "Подкаст"}},
                fetched_at=NOW,
            )
        )
        session.add_all(
            [
                a_video(
                    1, X1, title="A talk", description="Чат: t.me/fake_tg_1001"
                ),
                a_video(2, X1, title="telegram.ME/fake_tg_1001 — join us"),
                a_video(
                    3, X1, title="No link here", description="Just words."
                ),
                a_video(
                    4,
                    X1,
                    title="Writes YouTube",
                    description="youtube.com/@fakepodcast",
                ),
            ]
        )

    async with database.session() as session:
        inventory = await load_inventory(session, now=NOW)

    assert inventory.tg_channels == frozenset({A, B})
    assert inventory.tg_usernames == {A: "fake_tg_1001", B: "fake_tg_1002"}
    assert inventory.tg_titles == {A: "Fake", B: "A chat"}
    assert inventory.tg_linked_to == {B: A}
    assert inventory.tg_descriptions == {A: "Подкаст"}
    # The handle without its `@`, as the platform stores it.
    assert inventory.yt_handles == {X1: "fakepodcast"}
    assert inventory.yt_titles == {X1: "Fake Podcast"}
    assert inventory.yt_descriptions == {X1: "Our channel: t.me/fake_tg_1001"}
    assert inventory.yt_known.inventory == frozenset({X1})
    # One family, over both platforms, read by its unified keys.
    assert inventory.family_of == {f"tg:{A}": f"tg:{A}", f"yt:{X1}": f"tg:{A}"}
    # Only the stored videos whose text carries a Telegram link, the title
    # and the description read as one text and either may carry it.
    assert [
        (video.channel_id, video.text) for video in inventory.yt_videos
    ] == [
        (X1, "A talk Чат: t.me/fake_tg_1001"),
        (X1, "telegram.ME/fake_tg_1001 — join us "),
    ]
    assert inventory.tg_posts == []


async def test_the_loader_reads_the_links_a_reading_holds_and_no_empty_one(
    database: Database,
) -> None:
    """A channel's reading, as it is stored; a reading of no links and a
    refusal leave nothing to carry."""
    await youtube(database, (X1, SEED), (X2, CANDIDATE), (X3, CANDIDATE))
    links = [
        {"title": "Fake Notes (Telegram)", "address": "t.me/fake_tg_1001"},
        {
            "title": "Fake Hub on GitHub",
            "address": "github.com/fake-organisation",
        },
    ]
    async with database.session() as session:
        session.add_all(
            [
                YtRawChannelLink(
                    channel_id=X1, links=links, bytes=1, fetched_at=NOW
                ),
                YtRawChannelLink(
                    channel_id=X2, links=[], bytes=1, fetched_at=NOW
                ),
                YtRawChannelLink(
                    channel_id=X3,
                    links=None,
                    refused="gone",
                    bytes=1,
                    fetched_at=NOW,
                ),
            ]
        )

    async with database.session() as session:
        inventory = await load_inventory(session, now=NOW)

    assert inventory.yt_links == {X1: links}


async def test_where_the_link_was_written_is_stored_and_read_back(
    database: Database,
) -> None:
    await tg_channel(database, A)
    await youtube(database, (X1, SEED))
    await store(
        database,
        [
            proposed(
                (A, X1),
                0.5,
                description_direction=DescriptionDirection.YT_TO_TG,
                youtube_link_place=LinkPlace.LISTED,
            )
        ],
    )

    (row,) = await listed(database)

    assert (row.description_direction, row.youtube_link_place) == (
        DescriptionDirection.YT_TO_TG,
        LinkPlace.LISTED,
    )


def test_the_video_filter_admits_every_text_the_reader_finds_a_link_in() -> (
    None
):
    """The SQL filter is a superset of the reader: nothing is lost to it."""
    pattern = re.compile(VIDEO_PREFILTER, re.IGNORECASE)
    texts = [
        "Смотрите t.me/fake_tg_1001",
        "https://telegram.me/fake_tg_1001/123",
        "Наш канал: HTTPS://T.ME/FAKE_TG_1001",
        "telegram.dog/c/1001",
        "t.me/s/fake_tg_1001",
    ]
    for line in texts:
        assert extract_text_links(line), line
        assert pattern.search(line), line
    assert not pattern.search("youtube.com/@fakepodcast")
