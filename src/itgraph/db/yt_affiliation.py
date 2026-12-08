"""Reads and writes of the YouTube affiliation tables: runs and pairs.

``db/tg_affiliation.py``'s split, carried over: ``yt_affiliation_runs``
holds one row per detection run with the thresholds it used;
``yt_affiliation_candidates`` holds the pairs, their evidence, and the
operator's decision about each. A candidate points back at the run that
last measured it, which is what makes "under which thresholds was this
proposed" answerable without re-running anything.

Nothing here records that two channels share an owner — that is a review
decision and lives in ``db/yt_channels.py``. This module may only ever
propose, and read back what the confirmations imply.

Titles and handles are joined from ``yt_raw_channels.payload`` at read
time and stored nowhere: what YouTube said lives only in the raw layer,
so a candidate whose payload is gone prints ids and statuses only.
"""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass

from sqlalchemy import (
    ColumnElement,
    Text,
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
    AffiliationDecision,
    ChannelStatus,
    YtAffiliationCandidate,
    YtAffiliationRun,
    YtChannel,
    YtRawChannel,
)
from itgraph.yt.affiliation.detect import Candidate, Detection, Inventory
from itgraph.yt.affiliation.signals import Thresholds, Weights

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
    output needs a title, a handle and a status for each side, and
    fetching them per row would be a round trip per pair for a list the
    operator reads in one screen. Title and handle come from the stored
    payload and are absent for a channel whose payload is gone.
    """

    channel_a: str
    channel_b: str
    score: float
    decision: AffiliationDecision
    title_a: str | None
    title_b: str | None
    handle_a: str | None
    handle_b: str | None
    status_a: ChannelStatus
    status_b: ChannelStatus
    ref_direction: str | None
    shared_token: str | None
    shared_token_channels: int | None
    shared_token_field: str | None
    shared_token_shared: int | None
    shared_token_coverage: float | None
    corroborated_token: str | None
    corroborated_token_channels: int | None


def a_seed_on_a_side(
    side_a: type[YtChannel], side_b: type[YtChannel]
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


async def family_keys(session: AsyncSession) -> dict[str, str]:
    """Which family each channel belongs to, for the channels in one.

    Read from the ``yt_channel_families`` view — the connected components
    of the confirmed pairs, computed rather than stored, so it cannot
    disagree with the pairs it comes from. A channel absent from the
    result is its own family of one; callers wanting that spelled out use
    :func:`family_of`.

    The key is the lexicographically smallest channel id in the set. A
    label for the component, not a channel with any standing: families
    have no main channel, which is the whole point of reading them this
    way.
    """
    rows = await session.execute(
        select(
            column("channel_id", Text), column("family_key", Text)
        ).select_from(table("yt_channel_families"))
    )
    return {channel_id: key for channel_id, key in rows.all()}


def family_of(keys: Mapping[str, str], channel_id: str) -> str:
    """The family of one channel: its key, or itself when it has none."""
    return keys.get(channel_id, channel_id)


async def load_inventory(session: AsyncSession) -> Inventory:
    """Everything detection reads, in three queries.

    Fetched whole rather than queried per pair: 887 channels is 394 000
    pairs, and the signals emit pairs instead of being asked about them.
    The corpus fits in memory by a wide margin, so this is the cheap half
    of the run.

    No status filter. A family link on a rejected or candidate channel
    is true, costs nothing, and matters as soon as that channel is
    accepted — the same reading ``db/tg_affiliation.py`` made on Telegram,
    and the pairs a hidden link would have spared the operator are
    exactly the ones a status filter would have hidden forever.
    """
    known = set(await session.scalars(select(YtChannel.channel_id)))
    keys = await family_keys(session)
    families = {
        channel_id: family_of(keys, channel_id) for channel_id in known
    }

    payload_rows = (
        await session.execute(
            select(
                YtRawChannel.channel_id,
                YtRawChannel.payload["snippet"]["title"].astext,
                YtRawChannel.payload["snippet"]["description"].astext,
                YtRawChannel.payload["snippet"]["customUrl"].astext,
            )
        )
    ).all()

    titles: dict[str, str] = {}
    descriptions: dict[str, str] = {}
    handles: dict[str, set[str]] = {}
    channel_handles: dict[str, str] = {}
    for channel_id, title, description, handle in payload_rows:
        # customUrl is the only field the collector always gets back;
        # title and description can be absent, and a channel without a
        # title has no tokens to share.
        if title:
            titles[channel_id] = title
        if description:
            descriptions[channel_id] = description
        if handle:
            # Without its leading `@`: as the platform stores it, for the
            # shared token signal, which reads a camel-case boundary off
            # the spelling; and lowercased, for the lookup a reference in
            # a description resolves through.
            stored = handle.removeprefix("@")
            channel_handles[channel_id] = stored
            handles.setdefault(stored.lower(), set()).add(channel_id)

    return Inventory(
        titles=titles,
        descriptions=descriptions,
        handles={
            handle: frozenset(carriers) for handle, carriers in handles.items()
        },
        channel_handles=channel_handles,
        known_channels=frozenset(known),
        family_of=families,
    )


async def record_run(
    session: AsyncSession,
    detection: Detection,
    *,
    thresholds: Thresholds,
    weights: Weights,
) -> int:
    """Write the run's parameters and coverage, return its id.

    Called before the candidates so they can point at it. The coverage is
    stored rather than only printed: a run that proposed four pairs over
    90% description coverage and one that proposed four over 40% are
    different results, and only the denominator says which happened.
    """
    run = YtAffiliationRun(
        min_token_length=thresholds.min_token_length,
        max_token_channels=thresholds.max_token_channels,
        max_corroborated_channels=thresholds.max_corroborated_channels,
        min_token_coverage=thresholds.min_token_coverage,
        weight_reference=weights.reference,
        weight_group=weights.group,
        weight_token=weights.token,
        channels_scored=detection.channels_scored,
        with_payload=detection.with_payload,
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
    Re-running detection — after a refresh, or under a different
    threshold — must refresh the score and the evidence while leaving
    every confirmation and rejection exactly where it was. That is what
    makes a threshold cheap to re-try: it can never cost a review already
    done.

    Evidence columns *are* overwritten, nulls included: a signal that no
    longer fires under the new thresholds must stop claiming it did.
    """
    rows = [
        {
            "channel_a": candidate.pair[0],
            "channel_b": candidate.pair[1],
            "score": candidate.score,
            "run_id": run_id,
            "ref_direction": candidate.ref_direction,
            "shared_token": candidate.shared_token,
            "shared_token_channels": candidate.shared_token_channels,
            "shared_token_field": candidate.shared_token_field,
            "shared_token_shared": candidate.shared_token_shared,
            "shared_token_coverage": candidate.shared_token_coverage,
            "corroborated_token": candidate.corroborated_token,
            "corroborated_token_channels": candidate.corroborated_token_channels,
        }
        for candidate in candidates
    ]
    if not rows:
        return 0

    statement = insert(YtAffiliationCandidate).values(rows)
    await session.execute(
        statement.on_conflict_do_update(
            index_elements=[
                YtAffiliationCandidate.channel_a,
                YtAffiliationCandidate.channel_b,
            ],
            set_={
                "score": statement.excluded.score,
                "run_id": statement.excluded.run_id,
                "ref_direction": statement.excluded.ref_direction,
                "shared_token": statement.excluded.shared_token,
                "shared_token_channels": (
                    statement.excluded.shared_token_channels
                ),
                "shared_token_field": statement.excluded.shared_token_field,
                "shared_token_shared": statement.excluded.shared_token_shared,
                "shared_token_coverage": (
                    statement.excluded.shared_token_coverage
                ),
                "corroborated_token": statement.excluded.corroborated_token,
                "corroborated_token_channels": (
                    statement.excluded.corroborated_token_channels
                ),
            },
        )
    )
    return len(rows)


async def remove_unproposed(session: AsyncSession, *, run_id: int) -> None:
    """Remove the pairs that await review, are hidden and the run did not
    propose.

    ``db/tg_affiliation.py``'s rule, pair for pair. A hidden pair — no
    channel of it a seed — is never raised, and is stored for the day a
    side becomes one; a pair no signal proposes any more would have
    nothing to show that day, so the run that did not propose it takes
    it back. What the run proposed is what :func:`upsert_candidates`
    measured for it: every proposed pair carries the run's id. A shown
    pair stays on the review list for the operator to decide, and a
    decided row is never removed.
    """
    side_a = aliased(YtChannel)
    side_b = aliased(YtChannel)
    await session.execute(
        # DELETE ... USING: the sides arrive in the WHERE clause, as
        # `reject_all`'s do.
        delete(YtAffiliationCandidate).where(
            side_a.channel_id == YtAffiliationCandidate.channel_a,
            side_b.channel_id == YtAffiliationCandidate.channel_b,
            YtAffiliationCandidate.decision == AffiliationDecision.PENDING,
            ~a_seed_on_a_side(side_a, side_b),
            YtAffiliationCandidate.run_id.is_distinct_from(run_id),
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
    """
    side_a = aliased(YtChannel)
    side_b = aliased(YtChannel)
    # The payload joins are outer on purpose: a channel YouTube stopped
    # returning has no payload, its record and review stay, and a pair
    # naming it prints ids and statuses only.
    raw_a = aliased(YtRawChannel)
    raw_b = aliased(YtRawChannel)
    query = (
        select(
            YtAffiliationCandidate,
            side_a.status,
            side_b.status,
            raw_a.payload["snippet"]["title"].astext,
            raw_b.payload["snippet"]["title"].astext,
            func.ltrim(raw_a.payload["snippet"]["customUrl"].astext, "@"),
            func.ltrim(raw_b.payload["snippet"]["customUrl"].astext, "@"),
        )
        .join(side_a, side_a.channel_id == YtAffiliationCandidate.channel_a)
        .join(side_b, side_b.channel_id == YtAffiliationCandidate.channel_b)
        .outerjoin(raw_a, raw_a.channel_id == YtAffiliationCandidate.channel_a)
        .outerjoin(raw_b, raw_b.channel_id == YtAffiliationCandidate.channel_b)
    )
    if not include_decided:
        query = query.where(
            YtAffiliationCandidate.decision == AffiliationDecision.PENDING
        )
    if seeds_only:
        query = query.where(a_seed_on_a_side(side_a, side_b))
    # Ties break on the pair, so a bounded run is reproducible rather
    # than dependent on physical row order.
    query = query.order_by(
        YtAffiliationCandidate.score.desc(),
        YtAffiliationCandidate.channel_a,
        YtAffiliationCandidate.channel_b,
    )
    if limit is not None:
        query = query.limit(limit)

    return [
        CandidateRow(
            channel_a=candidate.channel_a,
            channel_b=candidate.channel_b,
            score=candidate.score,
            decision=candidate.decision,
            title_a=title_a,
            title_b=title_b,
            handle_a=handle_a,
            handle_b=handle_b,
            status_a=status_a,
            status_b=status_b,
            ref_direction=(
                candidate.ref_direction.value
                if candidate.ref_direction is not None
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
            corroborated_token=candidate.corroborated_token,
            corroborated_token_channels=candidate.corroborated_token_channels,
        )
        for (
            candidate,
            status_a,
            status_b,
            title_a,
            title_b,
            handle_a,
            handle_b,
        ) in (await session.execute(query)).all()
    ]
