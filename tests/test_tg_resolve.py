"""Resolving referenced channels — the one pass that talks to Telegram.

Telethon is a fake and sleeps are recorded, not taken. What is under test
is the queueing and the bookkeeping: which references are asked for, which
are skipped, and what each answer does to the inventory.
"""

from collections.abc import AsyncIterator, Sequence
from datetime import UTC, datetime

import pytest
from sqlalchemy import func, select, text
from telethon.tl.types import Username
from tgfakes import FakeTelegramClient, tl_channel, tl_user
from yt_channel_links_seed import seed_channel

from itgraph.db.models import (
    Channel,
    ChannelKind,
    ChannelStatus,
    CollectionCommand,
    DiscoverySource,
    Edge,
    PendingLinkSource,
    PendingMention,
    PendingMentionSource,
    Resolution,
    ResolutionKind,
    ResolutionOutcome,
)
from itgraph.db.session import Database
from itgraph.db.tg_channels import (
    NOT_A_CHANNEL,
    DiscoveredChannel,
    mark_channel,
    upsert_channels,
)
from itgraph.db.tg_edges import (
    MentionSource,
    add_pending_mentions,
    create_discovered_channels,
)
from itgraph.db.tg_link_sources import LinkSource, add_pending_links
from itgraph.db.tg_raw import store_messages
from itgraph.derive.tg_edges import derive_graph
from itgraph.tg.resolve import resolve_inventory

SRC = 1000000001
FWD_ID = 2000000001  # discovered by forward, resolved by id
FAIL_ID = 2000000002  # an id the session cannot place yet
NEWCOMER = 3000000001  # what @newcomer resolves to
MENTIONED_AT = datetime(2026, 3, 14, tzinfo=UTC)  # when a source named one


async def add_forward_channel(database: Database, tg_id: int) -> None:
    async with database.session() as session:
        await create_discovered_channels(
            session, tg_ids=[tg_id], discovered_via=DiscoverySource.FORWARD
        )


async def add_pending(
    database: Database, *usernames: str, sources: Sequence[int] = (SRC,)
) -> None:
    """Queue usernames, mentioned by the given source channels.

    Defaults to one source, which is what most tests want — the queue
    exists whatever the evidence behind it. Tests about the ordering pass
    several.
    """
    async with database.session() as session:
        await add_pending_mentions(
            session,
            [
                MentionSource(
                    channel_id=channel_id,
                    username=username,
                    referenced_at=MENTIONED_AT,
                )
                for username in usernames
                for channel_id in sources
            ],
        )


@pytest.fixture
async def inventory(database: Database) -> AsyncIterator[Database]:
    """One resolved seed channel; references are added per test."""
    async with database.session() as session:
        await upsert_channels(
            session,
            [DiscoveredChannel(SRC, "src_channel", "Source", False)],
            discovered_via=DiscoverySource.OWN_SUBSCRIPTIONS,
        )
        await mark_channel(
            session,
            SRC,
            status=ChannelStatus.SEED,
            kind=ChannelKind.PERSONAL,
        )
    # The migration stamps existing rows resolved; the fixture creates
    # them through the ORM, so mark the seed resolved by hand.
    async with database.session() as session:
        seed = await session.get(Channel, SRC)
        assert seed is not None
        seed.resolved_at = datetime(2026, 1, 1, tzinfo=UTC)
    yield database


async def channel(database: Database, tg_id: int) -> Channel | None:
    async with database.session() as session:
        return await session.get(Channel, tg_id)


async def pending_row(
    database: Database, username: str
) -> PendingMention | None:
    async with database.session() as session:
        return await session.get(PendingMention, username)


# --- resolving a channel by id ---------------------------------------


async def test_a_cached_id_resolves_to_a_channel(
    inventory: Database, slept: list[float]
) -> None:
    await add_forward_channel(inventory, FWD_ID)
    client = FakeTelegramClient(
        entities_by_id={
            FWD_ID: tl_channel(FWD_ID, username="forwarded", title="Fwd")
        }
    )

    summary = await resolve_inventory(client, inventory, delay=0)

    assert FWD_ID in client.resolved
    assert summary.resolved == 1
    resolved = await channel(inventory, FWD_ID)
    assert resolved is not None
    assert resolved.username == "forwarded"
    assert resolved.title == "Fwd"
    assert resolved.resolved_at is not None


async def test_an_uncached_id_is_recorded_as_a_failed_attempt(
    inventory: Database, slept: list[float]
) -> None:
    await add_forward_channel(inventory, FAIL_ID)
    # entities_by_id is empty: the session cannot place this id.
    client = FakeTelegramClient()

    summary = await resolve_inventory(client, inventory, delay=0)

    assert summary.failed == 1
    failed = await channel(inventory, FAIL_ID)
    assert failed is not None
    assert failed.resolved_at is None
    assert failed.resolve_attempts == 1
    assert failed.resolve_last_error is not None


async def test_a_supergroup_is_stored_as_a_chat(
    inventory: Database, slept: list[float]
) -> None:
    await add_forward_channel(inventory, FWD_ID)
    client = FakeTelegramClient(
        entities_by_id={
            FWD_ID: tl_channel(FWD_ID, username="grp", megagroup=True)
        }
    )

    await resolve_inventory(client, inventory, delay=0)

    resolved = await channel(inventory, FWD_ID)
    assert resolved is not None
    assert resolved.is_chat is True


async def test_a_channel_that_lists_its_usernames_is_stored_by_its_main_one(
    inventory: Database, slept: list[float]
) -> None:
    """Several usernames, a collectible one among them: Telegram leaves
    ``username`` empty and lists them, the main one first — read by
    ``username`` alone, the channel was recorded with none."""
    await add_forward_channel(inventory, FWD_ID)
    client = FakeTelegramClient(
        entities_by_id={
            FWD_ID: tl_channel(
                FWD_ID,
                title="Fwd",
                usernames=[
                    Username("forwarded_main", editable=False, active=True),
                    Username("forwarded_other", editable=True, active=True),
                ],
            )
        }
    )

    await resolve_inventory(client, inventory, delay=0)

    resolved = await channel(inventory, FWD_ID)
    assert resolved is not None
    assert resolved.username == "forwarded_main"
    assert resolved.title == "Fwd"


async def test_an_inactive_listed_username_names_no_channel(
    inventory: Database, slept: list[float]
) -> None:
    """A username its holder has not activated opens no channel, and is
    not stored as the channel's."""
    await add_forward_channel(inventory, FWD_ID)
    client = FakeTelegramClient(
        entities_by_id={
            FWD_ID: tl_channel(
                FWD_ID,
                title="Fwd",
                usernames=[Username("forwarded", editable=False, active=None)],
            )
        }
    )

    await resolve_inventory(client, inventory, delay=0)

    resolved = await channel(inventory, FWD_ID)
    assert resolved is not None
    assert resolved.username is None
    assert resolved.resolved_at is not None


# --- resolving a pending username ------------------------------------


async def test_a_pending_username_becomes_a_channel(
    inventory: Database, slept: list[float]
) -> None:
    await add_pending(inventory, "newcomer")
    client = FakeTelegramClient(
        entities={"newcomer": tl_channel(NEWCOMER, username="newcomer")}
    )

    summary = await resolve_inventory(client, inventory, delay=0)

    assert summary.discovered == 1
    created = await channel(inventory, NEWCOMER)
    assert created is not None
    assert created.username == "newcomer"
    assert created.discovered_via is DiscoverySource.MENTION
    assert created.resolved_at is not None
    # The pending row is gone once it has become a channel.
    assert await pending_row(inventory, "newcomer") is None


async def test_a_username_that_is_a_person_is_discarded(
    inventory: Database, slept: list[float]
) -> None:
    await add_pending(inventory, "someone")
    client = FakeTelegramClient(entities={"someone": tl_user(999)})

    summary = await resolve_inventory(client, inventory, delay=0)

    assert summary.not_channels == 1
    assert summary.discovered == 0
    # No channel row for the person, and the pending row is kept but
    # marked so a routine re-run leaves it alone.
    assert await channel(inventory, 999) is None
    row = await pending_row(inventory, "someone")
    assert row is not None
    assert row.attempts == 1
    assert row.last_error is not None


# --- pacing and rate limits ------------------------------------------


async def test_a_flood_wait_is_waited_out_then_the_request_retried(
    inventory: Database, slept: list[float]
) -> None:
    await add_forward_channel(inventory, FWD_ID)
    client = FakeTelegramClient(
        entities_by_id={FWD_ID: tl_channel(FWD_ID, username="forwarded")},
        resolve_floods={FWD_ID: 33},
    )

    summary = await resolve_inventory(client, inventory, delay=0)

    assert 33 in slept
    assert summary.resolved == 1
    assert summary.failed == 0


async def test_requests_are_paced_and_bounded_by_a_limit(
    inventory: Database, slept: list[float], no_long_pauses: None
) -> None:
    await add_forward_channel(inventory, FWD_ID)
    await add_forward_channel(inventory, FAIL_ID)
    client = FakeTelegramClient(
        entities_by_id={
            FWD_ID: tl_channel(FWD_ID, username="a"),
            FAIL_ID: tl_channel(FAIL_ID, username="b"),
        }
    )

    summary = await resolve_inventory(client, inventory, delay=2.5, limit=1)

    # Only one of the two was asked for; the limit stopped the run.
    assert len(client.resolved) == 1
    assert summary.resolved == 1
    # And that one request was preceded by a pause from the band around
    # the configured delay — drawn, not the delay repeated.
    assert len(slept) == 1
    assert 1.25 <= slept[0] <= 3.75


async def test_a_resolved_channel_is_not_revisited(
    inventory: Database, slept: list[float]
) -> None:
    await add_forward_channel(inventory, FWD_ID)
    client = FakeTelegramClient(
        entities_by_id={FWD_ID: tl_channel(FWD_ID, username="forwarded")}
    )
    await resolve_inventory(client, inventory, delay=0)

    again = FakeTelegramClient(
        entities_by_id={FWD_ID: tl_channel(FWD_ID, username="forwarded")}
    )
    summary = await resolve_inventory(again, inventory, delay=0)

    assert again.resolved == []
    assert summary.resolved == 0


# --- retrying failures -----------------------------------------------


async def test_a_failed_id_is_skipped_until_retry_failed(
    inventory: Database, slept: list[float]
) -> None:
    await add_forward_channel(inventory, FAIL_ID)
    # First run: the id cannot be placed, so it fails and counts an attempt.
    await resolve_inventory(FakeTelegramClient(), inventory, delay=0)

    # A routine second run does not ask about it again.
    routine = FakeTelegramClient(
        entities_by_id={FAIL_ID: tl_channel(FAIL_ID, username="late")}
    )
    routine_summary = await resolve_inventory(routine, inventory, delay=0)
    assert routine.resolved == []
    assert routine_summary.resolved == 0

    # With --retry-failed, and now that the session can place the id, it
    # resolves: a cache miss is provisional, not final.
    retry = FakeTelegramClient(
        entities_by_id={FAIL_ID: tl_channel(FAIL_ID, username="late")}
    )
    retry_summary = await resolve_inventory(
        retry, inventory, delay=0, retry_failed=True
    )
    assert FAIL_ID in retry.resolved
    assert retry_summary.resolved == 1
    resolved = await channel(inventory, FAIL_ID)
    assert resolved is not None
    assert resolved.username == "late"


# --- the two-cycle workflow ------------------------------------------


async def test_derive_resolve_derive_completes_a_mention_edge(
    inventory: Database, slept: list[float]
) -> None:
    """A mention edge lags one cycle: derive, resolve, derive.

    The first derivation cannot write the edge — it has only a username.
    Resolution turns the username into a channel, and the second
    derivation, now able to look it up, writes the edge.
    """
    async with inventory.session() as session:
        await store_messages(
            session,
            channel_id=SRC,
            payloads={
                7: {
                    "_": "Message",
                    "id": 7,
                    "date": "2026-03-14T09:00:00+00:00",
                    "message": "@newcomer",
                    "entities": [
                        {
                            "_": "MessageEntityMention",
                            "offset": 0,
                            "length": 9,
                        }
                    ],
                }
            },
        )

    first = await derive_graph(inventory)
    assert first.edges == 0
    assert first.pending == 1

    client = FakeTelegramClient(
        entities={"newcomer": tl_channel(NEWCOMER, username="newcomer")}
    )
    await resolve_inventory(client, inventory, delay=0)

    second = await derive_graph(inventory)
    assert second.edges == 1

    async with inventory.session() as session:
        rows = (await session.scalars(select(Edge))).all()
    assert len(rows) == 1
    assert rows[0].src_channel_id == SRC
    assert rows[0].dst_channel_id == NEWCOMER
    assert rows[0].kind.value == "mention"


async def test_a_long_flood_wait_halts_resolution(
    inventory: Database, slept: list[float]
) -> None:
    """A day-long wait stops the run instead of being slept through.

    Both queues with it: the halt is about the account, not about the
    reference that happened to be next.
    """
    await add_forward_channel(inventory, FWD_ID)
    await add_forward_channel(inventory, FAIL_ID)
    await add_pending(inventory, "newcomer")
    client = FakeTelegramClient(
        entities_by_id={
            FWD_ID: tl_channel(FWD_ID, username="a"),
            FAIL_ID: tl_channel(FAIL_ID, username="b"),
        },
        entities={"newcomer": tl_channel(NEWCOMER, username="newcomer")},
        resolve_floods={FAIL_ID: 86400},
    )

    summary = await resolve_inventory(client, inventory, delay=0)

    assert summary.halt is not None
    assert summary.halt.seconds == 86400
    assert 86400 not in slept
    # The first reference resolved before the halt, and is committed.
    assert summary.resolved == 1
    # The pending-username queue was never reached.
    assert "newcomer" not in client.resolved
    async with inventory.session() as session:
        assert await session.get(PendingMention, "newcomer") is not None


# --- the queue is worked by weight of evidence -------------------------


async def sources_of(database: Database, username: str) -> set[int]:
    async with database.session() as session:
        rows = await session.scalars(
            select(PendingMentionSource.channel_id).where(
                PendingMentionSource.username == username
            )
        )
        return set(rows)


async def test_the_most_mentioned_username_is_resolved_first(
    inventory: Database, slept: list[float]
) -> None:
    """One request, and it goes to the reference three channels made.

    `contacts.resolveUsername` is rationed by the day and cannot be
    batched, so which username a bounded run spends it on is the whole
    question this ordering answers.
    """
    await add_pending(inventory, "lonely", sources=[SRC])
    await add_pending(
        inventory, "popular", sources=[SRC, 2000000002, 2000000003]
    )

    client = FakeTelegramClient(
        entities={
            "popular": tl_channel(3000000001, username="popular"),
            "lonely": tl_channel(3000000002, username="lonely"),
        }
    )

    await resolve_inventory(client, inventory, delay=0, limit=1)

    assert client.resolved == ["popular"]


async def test_equal_evidence_falls_back_to_arrival_order(
    inventory: Database, slept: list[float]
) -> None:
    """A bounded run has to mean the same thing twice."""
    await add_pending(inventory, "first", sources=[SRC, 2000000002])
    await add_pending(inventory, "second", sources=[SRC, 2000000002])

    client = FakeTelegramClient(
        entities={
            "first": tl_channel(3000000001, username="first"),
            "second": tl_channel(3000000002, username="second"),
        }
    )
    await resolve_inventory(client, inventory, delay=0, limit=1)

    assert client.resolved == ["first"]


async def test_a_username_with_no_sources_is_worked_last(
    inventory: Database, slept: list[float]
) -> None:
    """Zero is a count, not a missing value: it sorts, and it sorts last."""
    async with inventory.session() as session:
        session.add(PendingMention(username="orphan"))
    await add_pending(inventory, "mentioned", sources=[SRC])

    client = FakeTelegramClient(
        entities={
            "mentioned": tl_channel(3000000001, username="mentioned"),
            "orphan": tl_channel(3000000002, username="orphan"),
        }
    )
    await resolve_inventory(client, inventory, delay=0, limit=1)

    assert client.resolved == ["mentioned"]


async def test_the_queue_can_be_bounded_by_evidence(
    inventory: Database, slept: list[float]
) -> None:
    await add_pending(inventory, "one_source", sources=[SRC])
    await add_pending(inventory, "two_sources", sources=[SRC, 2000000002])
    await add_pending(
        inventory, "three_sources", sources=[SRC, 2000000002, 2000000003]
    )

    client = FakeTelegramClient(
        entities={
            name: tl_channel(3000000000 + index, username=name)
            for index, name in enumerate(
                ("one_source", "two_sources", "three_sources"), start=1
            )
        }
    )
    await resolve_inventory(client, inventory, delay=0, min_sources=2)

    assert sorted(client.resolved) == ["three_sources", "two_sources"]
    # The thin end of the queue is left for a later run, not discarded.
    async with inventory.session() as session:
        assert await session.get(PendingMention, "one_source") is not None


async def test_sources_go_when_the_username_resolves(
    inventory: Database, slept: list[float]
) -> None:
    """The record must not outlive what it describes."""
    await add_pending(inventory, "newcomer", sources=[SRC, 2000000002])
    assert await sources_of(inventory, "newcomer") == {SRC, 2000000002}

    client = FakeTelegramClient(
        entities={"newcomer": tl_channel(3000000001, username="newcomer")}
    )
    await resolve_inventory(client, inventory, delay=0)

    assert await sources_of(inventory, "newcomer") == set()


async def test_an_unfilled_sources_record_is_reported_not_hidden(
    inventory: Database,
    slept: list[float],
    caplog: pytest.LogCaptureFixture,
) -> None:
    """ "Nothing mentions these" and "derive has not run" look identical.

    Both leave every username at zero sources. They mean opposite things,
    so the run says which one it is rather than letting arrival order
    quietly pass for a priority.
    """
    async with inventory.session() as session:
        session.add(PendingMention(username="orphan"))

    client = FakeTelegramClient(
        entities={"orphan": tl_channel(3000000001, username="orphan")}
    )
    with caplog.at_level("WARNING"):
        summary = await resolve_inventory(client, inventory, delay=0)

    assert "run `itgraph tg derive`" in caplog.text
    # Said, not enforced: the run still does its work.
    assert summary.discovered == 1


async def test_the_run_logs_the_evidence_it_ordered_by(
    inventory: Database,
    slept: list[float],
    caplog: pytest.LogCaptureFixture,
) -> None:
    """The priority should be readable in the log, not inferred from it."""
    await add_pending(inventory, "popular", sources=[SRC, 2000000002])

    client = FakeTelegramClient(
        entities={"popular": tl_channel(3000000001, username="popular")}
    )
    with caplog.at_level("INFO"):
        await resolve_inventory(client, inventory, delay=0)

    assert "resolving @popular (mentioned by 2 channels)" in caplog.text


# --- a queue entry whose channel already exists ------------------------


async def test_a_username_whose_channel_exists_is_not_requested(
    inventory: Database, slept: list[float]
) -> None:
    """The queue must not spend the day's quota re-learning what it has.

    A channel found both ways — forwarded from once, named once — resolves
    by the cheap id path and leaves the expensive path's row behind. The
    lookup could only return the channel already in the inventory.
    """
    async with inventory.session() as session:
        await upsert_channels(
            session,
            [DiscoveredChannel(NEWCOMER, "Newcomer", "Newcomer", False)],
            discovered_via=DiscoverySource.FORWARD,
        )
    # Stored normalised, the way derivation queues it; the channel's own
    # spelling carries capitals, which is what Telegram returned.
    await add_pending(inventory, "newcomer")

    client = FakeTelegramClient(
        entities={"newcomer": tl_channel(NEWCOMER, username="Newcomer")}
    )
    summary = await resolve_inventory(client, inventory, delay=0)

    assert client.resolved == []
    assert summary.discovered == 0


async def test_resolving_by_id_clears_the_pending_mention_it_answers(
    inventory: Database, slept: list[float]
) -> None:
    """No new dead rows: the deletion happens where they were created."""
    await add_forward_channel(inventory, FWD_ID)
    await add_pending(inventory, "forwarded")

    client = FakeTelegramClient(
        entities_by_id={FWD_ID: tl_channel(FWD_ID, username="Forwarded")}
    )
    summary = await resolve_inventory(client, inventory, delay=0)

    assert summary.resolved == 1
    # Answered by the id queue, so the username queue has nothing to do.
    assert await pending_row(inventory, "forwarded") is None
    assert "forwarded" not in client.resolved


# --- a run narrowed to one named channel -------------------------------


OTHER_ID = 2000000003  # a second channel discovered by forward


async def test_a_named_channel_is_the_whole_run(
    inventory: Database, slept: list[float]
) -> None:
    """One id in, one request out — and the mention queue untouched."""
    await add_forward_channel(inventory, FWD_ID)
    await add_forward_channel(inventory, OTHER_ID)
    await add_pending(inventory, "newcomer")
    client = FakeTelegramClient(
        entities_by_id={
            FWD_ID: tl_channel(FWD_ID, username="forwarded", title="Fwd"),
            OTHER_ID: tl_channel(OTHER_ID, username="other"),
        },
        entities={"newcomer": tl_channel(NEWCOMER, username="newcomer")},
    )

    summary = await resolve_inventory(client, inventory, delay=0, tg_id=FWD_ID)

    assert client.resolved == [FWD_ID]
    assert summary.resolved == 1
    assert summary.discovered == 0
    resolved = await channel(inventory, FWD_ID)
    assert resolved is not None
    assert resolved.username == "forwarded"
    # The other queue entry and the whole mention queue are left as they
    # were, for a later run to work in its own order.
    other = await channel(inventory, OTHER_ID)
    assert other is not None
    assert other.resolved_at is None
    assert await pending_row(inventory, "newcomer") is not None


async def test_a_named_channel_that_is_a_person_is_recorded_as_such(
    inventory: Database, slept: list[float]
) -> None:
    """Naming a channel changes which row is asked for, not what an
    answer means."""
    await add_forward_channel(inventory, FWD_ID)
    client = FakeTelegramClient(entities_by_id={FWD_ID: tl_user(FWD_ID)})

    summary = await resolve_inventory(client, inventory, delay=0, tg_id=FWD_ID)

    assert summary.not_channels == 1
    assert summary.resolved == 0
    row = await channel(inventory, FWD_ID)
    assert row is not None
    assert row.resolved_at is None
    assert row.username is None


async def test_a_named_channel_that_failed_needs_retry_failed(
    inventory: Database, slept: list[float]
) -> None:
    """The queue's rule, reached through the argument rather than around
    it: naming a channel says which, not anyway."""
    await add_forward_channel(inventory, FAIL_ID)
    await resolve_inventory(FakeTelegramClient(), inventory, delay=0)

    routine = FakeTelegramClient(
        entities_by_id={FAIL_ID: tl_channel(FAIL_ID, username="late")}
    )
    routine_summary = await resolve_inventory(
        routine, inventory, delay=0, tg_id=FAIL_ID
    )
    assert routine.resolved == []
    assert routine_summary.resolved == 0

    retry = FakeTelegramClient(
        entities_by_id={FAIL_ID: tl_channel(FAIL_ID, username="late")}
    )
    retry_summary = await resolve_inventory(
        retry, inventory, delay=0, tg_id=FAIL_ID, retry_failed=True
    )
    assert retry.resolved == [FAIL_ID]
    assert retry_summary.resolved == 1


async def test_a_named_run_does_not_read_the_mention_queue(
    inventory: Database, slept: list[float], caplog: pytest.LogCaptureFixture
) -> None:
    """The sources warning is about a queue a named run is not working,
    so it must not fire for one."""
    await add_forward_channel(inventory, FWD_ID)
    async with inventory.session() as session:
        # A pending mention with no sources recorded: exactly what makes
        # an unnamed run warn.
        session.add(PendingMention(username="unsourced"))

    client = FakeTelegramClient(
        entities_by_id={FWD_ID: tl_channel(FWD_ID, username="forwarded")}
    )
    with caplog.at_level("WARNING"):
        await resolve_inventory(client, inventory, delay=0, tg_id=FWD_ID)

    assert "no mention sources recorded" not in caplog.text


# --- the journal ------------------------------------------------------


async def journal_of(
    database: Database,
) -> list[tuple[CollectionCommand, ResolutionKind, ResolutionOutcome]]:
    async with database.session() as session:
        rows = await session.execute(
            select(
                Resolution.command, Resolution.kind, Resolution.outcome
            ).order_by(Resolution.id)
        )
        return [(command, kind, outcome) for command, kind, outcome in rows]


async def test_resolve_journals_each_answer_by_id_and_by_name(
    inventory: Database, slept: list[float]
) -> None:
    await add_forward_channel(inventory, FWD_ID)
    await add_forward_channel(inventory, FAIL_ID)
    await add_pending(inventory, "newcomer", "someone", "nobody")
    client = FakeTelegramClient(
        entities_by_id={FWD_ID: tl_channel(FWD_ID, username="forwarded")},
        entities={
            "newcomer": tl_channel(NEWCOMER, username="newcomer"),
            "someone": tl_user(999),
        },
    )

    await resolve_inventory(client, inventory, delay=0)

    resolve = CollectionCommand.RESOLVE
    by_id, by_name = ResolutionKind.ID, ResolutionKind.USERNAME
    assert sorted(await journal_of(inventory)) == sorted(
        [
            (resolve, by_id, ResolutionOutcome.CHANNEL),
            (resolve, by_id, ResolutionOutcome.FAILED),
            (resolve, by_name, ResolutionOutcome.CHANNEL),
            (resolve, by_name, ResolutionOutcome.NOT_CHANNEL),
            (resolve, by_name, ResolutionOutcome.FAILED),
        ]
    )


async def test_a_person_leaves_a_row_naming_nothing(
    inventory: Database, slept: list[float]
) -> None:
    await add_pending(inventory, "someone")
    client = FakeTelegramClient(entities={"someone": tl_user(999)})

    await resolve_inventory(client, inventory, delay=0)

    assert await journal_of(inventory) == [
        (
            CollectionCommand.RESOLVE,
            ResolutionKind.USERNAME,
            ResolutionOutcome.NOT_CHANNEL,
        )
    ]
    # The table has nowhere to put a name or an id, and nothing it holds
    # spells either.
    assert {column.name for column in Resolution.__table__.columns} == {
        "id",
        "requested_at",
        "command",
        "kind",
        "outcome",
    }
    async with inventory.session() as session:
        row = (
            await session.execute(
                text(
                    "SELECT command::text, kind::text, outcome::text, "
                    "pg_typeof(requested_at)::text FROM tg_resolutions"
                )
            )
        ).one()
    # The whole row: three enums and a moment. Not a search of the row's
    # text for the id — the moment's microseconds spelled `999` once.
    assert tuple(row) == (
        "resolve",
        "username",
        "not_channel",
        "timestamp with time zone",
    )


async def test_a_halt_is_journaled_as_failed(
    inventory: Database, slept: list[float]
) -> None:
    await add_forward_channel(inventory, FWD_ID)
    client = FakeTelegramClient(
        entities_by_id={FWD_ID: tl_channel(FWD_ID, username="a")},
        resolve_floods={FWD_ID: 86400},
    )

    summary = await resolve_inventory(client, inventory, delay=0)

    assert summary.halt is not None
    assert await journal_of(inventory) == [
        (
            CollectionCommand.RESOLVE,
            ResolutionKind.ID,
            ResolutionOutcome.FAILED,
        )
    ]
    # Nothing else is recorded on the channel: it is tried after the wait.
    waiting = await channel(inventory, FWD_ID)
    assert waiting is not None
    assert waiting.resolve_attempts == 0


# --- a name that a YouTube channel's link parked --------------------------


async def add_linked(database: Database, *usernames: str) -> None:
    """Queue usernames that a YouTube seed's links parked."""
    channel = await seed_channel(database, 9)
    async with database.session() as session:
        await add_pending_links(
            session,
            [
                LinkSource(yt_channel_id=channel, username=username)
                for username in usernames
            ],
        )
        await session.commit()


async def link_sources_of(database: Database, username: str) -> int:
    async with database.session() as session:
        return int(
            await session.scalar(
                select(func.count())
                .select_from(PendingLinkSource)
                .where(PendingLinkSource.username == username)
            )
            or 0
        )


async def test_a_linked_name_is_taken_ahead_of_the_mentioned(
    inventory: Database, slept: list[float]
) -> None:
    """Two names mentioned, then one a YouTube channel's link parked: the
    linked one is what a run of one request spends it on."""
    names = ("mentioned_first", "mentioned_second", "linked_last")
    await add_pending(inventory, *names[:2])
    await add_linked(inventory, names[2])
    client = FakeTelegramClient(
        entities={
            name: tl_channel(3000000001 + number, username=name)
            for number, name in enumerate(names)
        }
    )

    await resolve_inventory(client, inventory, delay=0, limit=1)

    assert client.resolved == ["linked_last"]


async def test_a_linked_name_that_failed_is_left_until_retry_failed(
    inventory: Database, slept: list[float]
) -> None:
    await add_linked(inventory, "linked_late")
    row = await pending_row(inventory, "linked_late")
    assert row is not None
    row.attempts = 1
    async with inventory.session() as session:
        await session.merge(row)
        await session.commit()
    client = FakeTelegramClient(
        entities={"linked_late": tl_channel(NEWCOMER, username="linked_late")}
    )

    await resolve_inventory(client, inventory, delay=0)
    assert client.resolved == []

    await resolve_inventory(client, inventory, delay=0, retry_failed=True)
    assert client.resolved == ["linked_late"]


async def test_a_linked_name_becomes_a_candidate_under_the_link(
    inventory: Database, slept: list[float]
) -> None:
    """One lookup, and nothing else asked of Telegram. The record is a
    candidate under the link's own source, and the queue forgets the
    name, its link source with it."""
    await add_linked(inventory, "linked_channel")
    client = FakeTelegramClient(
        entities={
            "linked_channel": tl_channel(
                NEWCOMER, username="linked_channel", title="Linked"
            )
        }
    )

    summary = await resolve_inventory(client, inventory, delay=0)

    assert client.resolved == ["linked_channel"]
    assert client.requests == []
    assert summary.discovered == 1
    created = await channel(inventory, NEWCOMER)
    assert created is not None
    assert created.status is ChannelStatus.CANDIDATE
    assert created.discovered_via is DiscoverySource.YOUTUBE_LINK
    assert (created.username, created.title, created.is_chat) == (
        "linked_channel",
        "Linked",
        False,
    )
    assert await pending_row(inventory, "linked_channel") is None
    assert await link_sources_of(inventory, "linked_channel") == 0


async def test_a_linked_chat_is_a_candidate_chat_under_the_link(
    inventory: Database, slept: list[float]
) -> None:
    await add_linked(inventory, "linked_chat")
    client = FakeTelegramClient(
        entities={
            "linked_chat": tl_channel(
                NEWCOMER, username="linked_chat", megagroup=True
            )
        }
    )

    await resolve_inventory(client, inventory, delay=0)

    created = await channel(inventory, NEWCOMER)
    assert created is not None
    assert created.is_chat is True
    assert created.discovered_via is DiscoverySource.YOUTUBE_LINK


async def test_a_name_mentioned_and_linked_is_created_under_the_link(
    inventory: Database, slept: list[float]
) -> None:
    await add_pending(inventory, "both_ways")
    await add_linked(inventory, "both_ways")
    client = FakeTelegramClient(
        entities={"both_ways": tl_channel(NEWCOMER, username="both_ways")}
    )

    await resolve_inventory(client, inventory, delay=0)

    created = await channel(inventory, NEWCOMER)
    assert created is not None
    assert created.discovered_via is DiscoverySource.YOUTUBE_LINK


async def test_a_linked_name_that_is_a_bot_creates_no_record(
    inventory: Database, slept: list[float]
) -> None:
    """Refused as a resolution refuses a person, and asked once: a
    second run, and a derivation over the same link, leave it alone."""
    await add_linked(inventory, "linked_bot")
    client = FakeTelegramClient(
        entities={"linked_bot": tl_user(999, bot=True)}
    )

    first = await resolve_inventory(client, inventory, delay=0)

    assert first.not_channels == 1
    assert await channel(inventory, 999) is None
    row = await pending_row(inventory, "linked_bot")
    assert row is not None
    assert (row.attempts, row.last_error) == (1, NOT_A_CHANNEL)
    await derive_graph(inventory)
    await resolve_inventory(client, inventory, delay=0)
    assert client.resolved == ["linked_bot"]


async def test_the_run_says_a_linked_name_is_linked(
    inventory: Database,
    slept: list[float],
    caplog: pytest.LogCaptureFixture,
) -> None:
    await add_linked(inventory, "linked_late")
    client = FakeTelegramClient(
        entities={"linked_late": tl_channel(NEWCOMER, username="linked_late")}
    )

    with caplog.at_level("INFO"):
        await resolve_inventory(client, inventory, delay=0)

    assert (
        "resolving @linked_late (a YouTube channel links to it)" in caplog.text
    )
