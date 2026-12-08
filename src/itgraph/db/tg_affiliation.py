"""Reads and writes of the affiliation tables: runs and candidate pairs.

Two tables, and the split between them is the point. ``tg_affiliation_runs``
holds one row per detection run with the thresholds it used;
``tg_affiliation_candidates`` holds the pairs, their evidence, and the
operator's decision about each. A candidate points back at the run that
last measured it, which is what makes "under which thresholds was this
proposed" answerable without re-running anything.

Nothing here records that two channels share an author — that is a review
decision and lives in ``db/tg_channels.py``. This module may only ever
propose, and read back what the confirmations imply — and take back a
proposal no signal makes any more, where nothing shown depends on it.
"""

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass

from sqlalchemy import (
    BigInteger,
    ColumnElement,
    column,
    delete,
    func,
    or_,
    select,
    table,
)
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from itgraph.db.models import (
    AffiliationCandidate,
    AffiliationDecision,
    AffiliationRun,
    Channel,
    ChannelStatus,
    Edge,
    EdgeKind,
    RawChannel,
)
from itgraph.tg.affiliation.detect import Candidate, Detection, Inventory
from itgraph.tg.affiliation.signals import Thresholds, Weights

__all__ = [
    "CandidateRow",
    "a_seed_on_a_side",
    "family_keys",
    "family_of",
    "list_candidates",
    "load_inventory",
    "record_run",
    "remove_unproposed",
    "upsert_candidates",
]


@dataclass(frozen=True, slots=True)
class CandidateRow:
    """One candidate joined to both channels, ready to print.

    The join happens in the query rather than at the call site: the
    output needs a username, a title and a status for each side, and
    fetching them per row would be a hundred round-trips for a list the
    operator reads in one screen.
    """

    channel_a: int
    channel_b: int
    score: float
    decision: AffiliationDecision
    username_a: str | None
    username_b: str | None
    title_a: str | None
    title_b: str | None
    status_a: ChannelStatus
    status_b: ChannelStatus
    about_direction: str | None
    shared_token: str | None
    shared_token_channels: int | None
    shared_token_field: str | None
    shared_token_shared: int | None
    shared_token_coverage: float | None
    handle_token: str | None
    handle_token_channels: int | None
    out_share: float | None
    out_share_edges: int | None
    out_share_src: int | None
    edges_a_to_b: int | None
    edges_b_to_a: int | None


def a_seed_on_a_side(
    side_a: type[Channel], side_b: type[Channel]
) -> ColumnElement[bool]:
    """Whether a pair has a seed on at least one side: what puts it on
    the review list.

    Read by ``list_candidates``, by ``shown_pending`` and by the removal
    of the pairs the list hides, so that the three cannot disagree about
    which pairs are shown.
    """
    return or_(
        side_a.status == ChannelStatus.SEED,
        side_b.status == ChannelStatus.SEED,
    )


async def family_keys(session: AsyncSession) -> dict[int, int]:
    """Which family each channel belongs to, for the channels in one.

    Read from the ``tg_channel_families`` view — the connected components of
    the confirmed pairs, computed rather than stored, so it cannot
    disagree with the pairs it comes from. A channel absent from the
    result is its own family of one; callers wanting that spelled out use
    :func:`family_of`.

    The key is the smallest channel id in the set. A label for the
    component, not a channel with any standing: families have no main
    channel, which is the whole point of reading them this way.
    """
    rows = await session.execute(
        select(
            column("channel_id", BigInteger), column("family_key", BigInteger)
        ).select_from(table("tg_channel_families"))
    )
    return {channel_id: key for channel_id, key in rows.all()}


def family_of(keys: Mapping[int, int], channel_id: int) -> int:
    """The family of one channel: its key, or itself when it has none.

    The one place ``COALESCE(family_key, tg_id)`` is spelled in Python,
    so "a solo channel is its own family of one" is stated once rather
    than assumed at every call site.
    """
    return keys.get(channel_id, channel_id)


async def load_inventory(
    session: AsyncSession, *, edge_kinds: Sequence[EdgeKind]
) -> Inventory:
    """Everything detection reads, in five queries.

    Fetched whole rather than queried per pair: 504 channels is 127 000
    pairs, and the signals emit pairs instead of being asked about them.
    The corpus fits in memory by a wide margin — 15 651 edges, 500
    usernames, 195 descriptions — so this is the cheap half of the run.

    The edge kinds are applied here, at the only place edges are read, so
    both edge-based signals see exactly the same filtered counts.

    No status filter. 10 of 19 concentration candidates on the real
    inventory point at a channel that is not a seed and 2 at a rejected
    one; dropping them would remove most of the signal to spare the
    operator rows they can already see the status of. A family link on a
    non-seed is true, costs nothing, and matters as soon as that channel
    is accepted.
    """
    channel_rows = (
        await session.execute(
            select(
                Channel.tg_id,
                Channel.username,
                Channel.title,
                Channel.linked_to,
            )
        )
    ).all()

    usernames: dict[int, str] = {}
    titles: dict[int, str] = {}
    linked_to: dict[int, int] = {}
    known: set[int] = set()
    for tg_id, username, title, linked in channel_rows:
        known.add(tg_id)
        # Both as the platform stores them: a camel-case boundary is read
        # off the spelling, so the username is not lowercased here. The
        # one reader that needs the lowercase form, the description
        # signal, lowercases it where it builds its lookup.
        if username:
            usernames[tg_id] = username
        if title:
            titles[tg_id] = title
        if linked is not None:
            linked_to[tg_id] = linked

    # The family of every channel, spelled out for all of them: detection
    # compares two keys and a channel in no family has to answer with
    # itself rather than with nothing.
    keys = await family_keys(session)
    families = {tg_id: family_of(keys, tg_id) for tg_id in known}

    description_rows = (
        await session.execute(
            select(
                RawChannel.channel_id,
                RawChannel.payload["full_chat"]["about"].astext,
            )
        )
    ).all()
    descriptions = {
        channel_id: about for channel_id, about in description_rows if about
    }

    edge_rows = (
        await session.execute(
            select(Edge.src_channel_id, Edge.dst_channel_id, func.count())
            .where(Edge.kind.in_(edge_kinds))
            .group_by(Edge.src_channel_id, Edge.dst_channel_id)
        )
    ).all()
    edges = {(src, dst): count for src, dst, count in edge_rows}

    return Inventory(
        usernames=usernames,
        titles=titles,
        descriptions=descriptions,
        edges=edges,
        known_channels=frozenset(known),
        linked_to=linked_to,
        family_of=families,
    )


async def record_run(
    session: AsyncSession,
    detection: Detection,
    *,
    thresholds: Thresholds,
    weights: Weights,
    edge_kinds: Sequence[EdgeKind],
) -> int:
    """Write the run's parameters and coverage, return its id.

    Called before the candidates so they can point at it. The coverage is
    stored rather than only printed: a run that proposed four pairs over
    40% description coverage and one that proposed four over full
    coverage are different results, and only the denominator says which
    happened.
    """
    run = AffiliationRun(
        min_out_edges=thresholds.min_out_edges,
        max_share_min=thresholds.max_share_min,
        min_token_length=thresholds.min_token_length,
        max_token_channels=thresholds.max_token_channels,
        min_mutual_edges=thresholds.min_mutual_edges,
        max_handle_token_channels=thresholds.max_handle_token_channels,
        min_token_coverage=thresholds.min_token_coverage,
        edge_kinds=[kind.value for kind in edge_kinds],
        weight_about=weights.about,
        weight_token=weights.token,
        weight_share=weights.share,
        weight_mutual=weights.mutual,
        weight_handle=weights.handle,
        channels_scored=detection.channels_scored,
        with_description=detection.with_description,
        refs_outside_inventory=detection.refs_outside_inventory,
    )
    session.add(run)
    await session.flush()
    return run.id


async def upsert_candidates(
    session: AsyncSession, candidates: Iterable[Candidate], *, run_id: int
) -> int:
    """Insert new pairs, refresh the measurement of known ones.

    The decision columns are deliberately absent from the update set.
    Re-running detection — after more history, or under a different
    threshold — must refresh the score and the evidence while leaving
    every confirmation and rejection exactly where it was. That is what
    makes a threshold cheap to re-try: it can never cost a review already
    done.

    Evidence columns *are* overwritten, nulls included: a signal that no
    longer fires under the new thresholds must stop claiming it did.
    Anything else would leave a candidate displaying evidence the current
    parameters do not support.
    """
    rows = [
        {
            "channel_a": candidate.pair[0],
            "channel_b": candidate.pair[1],
            "score": candidate.score,
            "run_id": run_id,
            "about_direction": candidate.about_direction,
            "shared_token": candidate.shared_token,
            "shared_token_channels": candidate.shared_token_channels,
            "shared_token_field": candidate.shared_token_field,
            "shared_token_shared": candidate.shared_token_shared,
            "shared_token_coverage": candidate.shared_token_coverage,
            "handle_token": candidate.handle_token,
            "handle_token_channels": candidate.handle_token_channels,
            "out_share": candidate.out_share,
            "out_share_edges": candidate.out_share_edges,
            "out_share_src": candidate.out_share_src,
            "edges_a_to_b": candidate.edges_a_to_b,
            "edges_b_to_a": candidate.edges_b_to_a,
        }
        for candidate in candidates
    ]
    if not rows:
        return 0

    statement = insert(AffiliationCandidate).values(rows)
    await session.execute(
        statement.on_conflict_do_update(
            index_elements=[
                AffiliationCandidate.channel_a,
                AffiliationCandidate.channel_b,
            ],
            set_={
                "score": statement.excluded.score,
                "run_id": statement.excluded.run_id,
                "about_direction": statement.excluded.about_direction,
                "shared_token": statement.excluded.shared_token,
                "shared_token_channels": (
                    statement.excluded.shared_token_channels
                ),
                "shared_token_field": statement.excluded.shared_token_field,
                "shared_token_shared": statement.excluded.shared_token_shared,
                "shared_token_coverage": (
                    statement.excluded.shared_token_coverage
                ),
                "handle_token": statement.excluded.handle_token,
                "handle_token_channels": (
                    statement.excluded.handle_token_channels
                ),
                "out_share": statement.excluded.out_share,
                "out_share_edges": statement.excluded.out_share_edges,
                "out_share_src": statement.excluded.out_share_src,
                "edges_a_to_b": statement.excluded.edges_a_to_b,
                "edges_b_to_a": statement.excluded.edges_b_to_a,
            },
        )
    )
    return len(rows)


async def remove_unproposed(session: AsyncSession, *, run_id: int) -> None:
    """Remove the pairs that await review, are hidden and the run did not
    propose.

    A hidden pair — no channel of it in scope — is never raised, and is
    stored for the day a side becomes a seed. A pair no signal proposes
    any more would have nothing to show that day, so the run that did
    not propose it takes it back. What the run proposed is what
    :func:`upsert_candidates` measured for it: every proposed pair
    carries the run's id.

    A shown pair stays on the review list for the operator to decide,
    and a decided row is never removed: a rejection is the record that
    stops the same pair being proposed again.
    """
    side_a = aliased(Channel)
    side_b = aliased(Channel)
    await session.execute(
        # DELETE ... USING: the sides arrive in the WHERE clause, as
        # `reject_all`'s do.
        delete(AffiliationCandidate).where(
            side_a.tg_id == AffiliationCandidate.channel_a,
            side_b.tg_id == AffiliationCandidate.channel_b,
            AffiliationCandidate.decision == AffiliationDecision.PENDING,
            ~a_seed_on_a_side(side_a, side_b),
            AffiliationCandidate.run_id.is_distinct_from(run_id),
        )
    )


async def list_candidates(
    session: AsyncSession,
    *,
    limit: int | None = None,
    include_decided: bool = False,
    seeds_only: bool = True,
) -> list[CandidateRow]:
    """Candidates ranked strongest first, with both channels' identity.

    Decided pairs are hidden by default and kept, never deleted — a
    rejection is the record that stops the same pair being proposed
    again, and it is only useful while it can still be read.

    ``seeds_only`` hides a pair in which neither channel is a seed. It
    filters the *reading*, not the detection: a hidden pair a signal
    proposes is computed and stored all the same, because a channel
    accepted next week turns its pair into one worth reviewing without
    anything needing to be recomputed. One no signal proposes any more
    is removed by the run that left it out
    (:func:`remove_unproposed`).

    The hidden pairs cost three of the four other signals nothing at
    all, and that is structural rather than lucky. Edges exist only for
    channels backfill walked, and backfill walks seeds; descriptions
    exist only for channels the metadata pass fetched, and it runs on
    seeds. So concentration, mutual density and description references
    always have a seed on at least one side already. On the real
    inventory on 2026-12-08 every pair awaiting review was one of them —
    69, each proposed by the shared token signal alone — and the first
    run under the gate removes every one.
    """
    side_a = aliased(Channel)
    side_b = aliased(Channel)
    query = (
        select(AffiliationCandidate, side_a, side_b)
        .join(side_a, side_a.tg_id == AffiliationCandidate.channel_a)
        .join(side_b, side_b.tg_id == AffiliationCandidate.channel_b)
    )
    if not include_decided:
        query = query.where(
            AffiliationCandidate.decision == AffiliationDecision.PENDING
        )
    if seeds_only:
        query = query.where(a_seed_on_a_side(side_a, side_b))
    # Ties break on the pair, so a bounded run is reproducible rather
    # than dependent on physical row order.
    query = query.order_by(
        AffiliationCandidate.score.desc(),
        AffiliationCandidate.channel_a,
        AffiliationCandidate.channel_b,
    )
    if limit is not None:
        query = query.limit(limit)

    return [
        CandidateRow(
            channel_a=candidate.channel_a,
            channel_b=candidate.channel_b,
            score=candidate.score,
            decision=candidate.decision,
            username_a=channel_a.username,
            username_b=channel_b.username,
            title_a=channel_a.title,
            title_b=channel_b.title,
            status_a=channel_a.status,
            status_b=channel_b.status,
            about_direction=(
                candidate.about_direction.value
                if candidate.about_direction is not None
                else None
            ),
            shared_token=candidate.shared_token,
            shared_token_channels=candidate.shared_token_channels,
            shared_token_field=(
                candidate.shared_token_field.value
                if candidate.shared_token_field is not None
                else None
            ),
            shared_token_shared=candidate.shared_token_shared,
            shared_token_coverage=candidate.shared_token_coverage,
            handle_token=candidate.handle_token,
            handle_token_channels=candidate.handle_token_channels,
            out_share=candidate.out_share,
            out_share_edges=candidate.out_share_edges,
            out_share_src=candidate.out_share_src,
            edges_a_to_b=candidate.edges_a_to_b,
            edges_b_to_a=candidate.edges_b_to_a,
        )
        for candidate, channel_a, channel_b in (
            await session.execute(query)
        ).all()
    ]
