"""Reads and writes of the tables of the pairs across the platforms.

``db/tg_affiliation.py``'s split, carried over to a pair that belongs to
neither platform alone: ``affiliation_runs`` holds one row per detection
run with the thresholds it used; ``affiliation_candidates`` holds the
pairs, their evidence, and the operator's decision about each. A
candidate points back at the run that last measured it, which is what
makes "under which thresholds was this proposed" answerable without
re-running anything.

Nothing here records that two channels share an author as a result of a
signal — that is a review decision, and :func:`confirm_affiliation` is the
one way it is written. What YouTube said stays in ``yt_raw_*``: no title,
handle or description is copied here. A pair may name a channel the
inventory does not hold, by its id alone, and nothing creates its record
but a confirmation — so every read here that looks at the pair's YouTube
side does without a record being there.

One family over three tables. The pairs confirmed here join a Telegram
family and a YouTube one, and both platforms' own views read the family
over both (:func:`one_family` is what the list and the offers ask).
"""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import (
    ColumnElement,
    Text,
    and_,
    cast,
    column,
    delete,
    func,
    literal,
    or_,
    select,
    table,
    update,
)
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import InstrumentedAttribute, aliased

from itgraph.affiliation.detect import Candidate, Detection, Inventory
from itgraph.affiliation.signals import Pair, Thresholds, Video, Weights
from itgraph.db.models import (
    AffiliationDecision,
    CandidateOrigin,
    Channel,
    ChannelStatus,
    CrossAffiliationCandidate,
    CrossAffiliationOffer,
    CrossAffiliationRun,
    RawChannel,
    YtChannel,
    YtDiscoverySource,
    YtRawChannel,
    YtRawChannelLink,
    YtRawVideo,
)
from itgraph.db.tg_affiliation import family_keys as telegram_family_keys
from itgraph.db.yt_channels import create_channels
from itgraph.db.yt_telegram_links import known_answers, own_seed_posts
from itgraph.derive.tg_references import TELEGRAM_LINK_PREFILTER

__all__ = [
    "VIDEO_PREFILTER",
    "CandidateRow",
    "a_seed_on_a_side",
    "channel_families",
    "confirm_affiliation",
    "count_shown_pending",
    "family_of_key",
    "list_candidates",
    "load_inventory",
    "one_family",
    "record_run",
    "reject_affiliation",
    "reject_all",
    "remove_unproposed",
    "shown_pending",
    "unified_family_keys",
    "upsert_candidates",
    "withdraw_affiliation",
]

# A superset of every video whose text the Telegram reader finds a link
# in: the reader's own prefilter of a link in plain text. Being a
# superset is what makes it safe; the reader stays the authority.
VIDEO_PREFILTER = TELEGRAM_LINK_PREFILTER

# Rows fetched per round trip while streaming the videos.
_BATCH = 500


@dataclass(frozen=True, slots=True)
class CandidateRow:
    """One candidate joined to both channels, ready to print.

    The join happens in the query rather than at the call site: the
    output needs a username, a title and a status for the Telegram side
    and a title for the YouTube one, and fetching them per row would be a
    round trip per pair for a list the operator reads in one screen.

    The YouTube side is absent whole — no status, no title, no handle —
    for a channel the inventory does not hold: the row then names it by
    its id, and its title comes from the stored payload and nowhere else.
    """

    tg_channel_id: int
    yt_channel_id: str
    score: float
    decision: AffiliationDecision
    username_tg: str | None
    title_tg: str | None
    status_tg: ChannelStatus
    title_yt: str | None
    handle_yt: str | None
    status_yt: ChannelStatus | None
    description_direction: str | None
    youtube_link_place: str | None
    same_handle: bool | None
    same_title: bool | None
    shared_token: str | None
    shared_token_field: str | None
    shared_token_shared: int | None
    shared_token_coverage: float | None
    shared_token_tg_channels: int | None
    shared_token_yt_channels: int | None
    link_posts: int | None
    link_days: int | None
    link_share: float | None
    video_count: int | None
    video_chat_count: int | None


# --- one family over three tables ------------------------------------------


def channel_families() -> Any:
    """The ``channel_families`` view, as something a query can read.

    Declared once, here, for every reader that compares two channels'
    families over both platforms. A channel is its platform beside its
    id there — ``tg`` with ``1001``, not ``tg:1001`` — and its family's
    key is a ``tg:<id>`` or an ``yt:<id>``, the family's least over both.
    """
    return (
        select(
            column("platform", Text).label("platform"),
            column("channel_id", Text).label("channel_id"),
            column("family_key", Text).label("family_key"),
        )
        .select_from(table("channel_families"))
        .subquery("families")
    )


async def unified_family_keys(session: AsyncSession) -> dict[str, str]:
    """Which family each channel belongs to over both platforms, keyed
    ``tg:<id>`` and ``yt:<id>``, for the channels in one.

    Read from the ``channel_families`` view — the connected components of
    the confirmed pairs of all three tables, computed rather than stored,
    so it cannot disagree with the pairs it comes from. A channel absent
    from the result is its own family of one; callers wanting that spelled
    out use :func:`family_of_key`.

    The key is the family's least key under ``"C"``, a Telegram channel's
    wherever the family has one. A label for the component, not a channel
    with any standing: families have no main channel.
    """
    families = channel_families()
    rows = await session.execute(
        select(
            families.c.platform, families.c.channel_id, families.c.family_key
        )
    )
    return {
        f"{platform}:{channel_id}": key
        for platform, channel_id, key in rows.all()
    }


def family_of_key(keys: Mapping[str, str], key: str) -> str:
    """The family of one channel: its key, or itself when it has none."""
    return keys.get(key, key)


def one_family(
    tg_channel_id: InstrumentedAttribute[int],
    yt_channel_id: InstrumentedAttribute[str],
) -> ColumnElement[bool]:
    """Whether a Telegram channel and a YouTube one are already one
    family, as :func:`unified_family_keys` reads it: each one's key in the
    families view, or the channel itself where it is in none.

    Through pairs of either platform: a Telegram channel confirmed with
    the same YouTube family as another is one family with it already, and
    the pair has nothing left to decide.
    """
    families = channel_families()

    def key(
        platform: str,
        channel: ColumnElement[Any] | InstrumentedAttribute[Any],
    ) -> ColumnElement[str]:
        return (
            select(families.c.family_key)
            .where(
                families.c.platform == platform,
                families.c.channel_id == channel,
            )
            .scalar_subquery()
        )

    # Each channel's own key, `tg:<id>` or `yt:<id>`: what it is keyed by
    # where it is in no family.
    telegram = cast(tg_channel_id, Text)
    telegram_alone = literal("tg:", Text) + telegram
    youtube_alone = literal("yt:", Text) + yt_channel_id
    left = func.coalesce(key("tg", telegram), telegram_alone).collate("C")
    right = func.coalesce(key("yt", yt_channel_id), youtube_alone).collate("C")
    return left == right


# --- what the review list shows --------------------------------------------


def a_seed_on_a_side() -> ColumnElement[bool]:
    """Whether a pair has a seed on at least one side: what puts it on the
    review list.

    Each side asked on its own, in a subquery, so that a pair whose
    YouTube channel the inventory does not hold is still a row here — and
    is hidden, a channel with no record being no seed. Read by
    :func:`shown_pending` and by the removal of the pairs the list hides,
    so the two cannot disagree about which pairs are shown.
    """
    telegram = (
        select(Channel.tg_id)
        .where(
            Channel.tg_id == CrossAffiliationCandidate.tg_channel_id,
            Channel.status == ChannelStatus.SEED,
        )
        .exists()
    )
    youtube = (
        select(YtChannel.channel_id)
        .where(
            YtChannel.channel_id == CrossAffiliationCandidate.yt_channel_id,
            YtChannel.status == ChannelStatus.SEED,
        )
        .exists()
    )
    return or_(telegram, youtube)


def shown_pending() -> ColumnElement[bool]:
    """A pair the review list shows, as one predicate: the decision
    pending, a seed on at least one side.

    ``list_candidates``'s ``seeds_only`` reading, as a predicate. The bulk
    rejection answers the list the operator reads, and this helper is what
    keeps "what the list shows", "what one statement rejects" and "what
    the bot is offered" (``db/affiliation_offers.py``) the same set. It
    joins nothing in: the sides arrive in subqueries, so an ``UPDATE``
    takes it as it is.
    """
    return and_(
        CrossAffiliationCandidate.decision == AffiliationDecision.PENDING,
        a_seed_on_a_side(),
    )


# --- loading ---------------------------------------------------------------


async def load_inventory(
    session: AsyncSession, *, now: datetime | None = None
) -> Inventory:
    """Everything detection reads, as of one moment.

    One transaction at ``REPEATABLE READ``, as the links to YouTube are
    read (``db/yt_telegram_links.py``): the inventory, the stored
    payloads, the lookups, the families and the posts are read as of one
    moment, so a lookup run landing between two of the queries cannot
    make a name both answered and awaiting. Must be the first thing done
    in the session's transaction: the isolation level is set on it.

    Fetched whole rather than queried per pair: the signals emit pairs
    instead of being asked about them, and the corpus fits in memory by a
    wide margin.

    No status filter, as on both platforms: a family link on a channel
    that is not a seed is true, costs nothing, and matters as soon as that
    channel is accepted.
    """
    await session.connection(
        execution_options={"isolation_level": "REPEATABLE READ"}
    )
    moment = now or datetime.now(UTC)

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
        # As the platform stores it: a camel-case boundary is read off the
        # spelling. The readers that need the lowercase form — a link's
        # username, the same handle — lowercase it where they build their
        # lookup.
        if username:
            usernames[tg_id] = username
        if title:
            titles[tg_id] = title
        if linked is not None:
            linked_to[tg_id] = linked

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

    snippet = YtRawChannel.payload["snippet"]
    payload_rows = (
        await session.execute(
            select(
                YtRawChannel.channel_id,
                snippet["title"].astext,
                snippet["description"].astext,
                snippet["customUrl"].astext,
            )
        )
    ).all()
    yt_titles: dict[str, str] = {}
    yt_descriptions: dict[str, str] = {}
    yt_handles: dict[str, str] = {}
    for channel_id, title, description, handle in payload_rows:
        # `customUrl` is the only field the collector always gets back; a
        # channel without a title has no tokens to share.
        if title:
            yt_titles[channel_id] = title
        if description:
            yt_descriptions[channel_id] = description
        if handle:
            # Without its leading `@`, as the platform stores it.
            yt_handles[channel_id] = handle.removeprefix("@")

    # What answers a linked name without a request, and the families.
    answers = await known_answers(session, moment)
    telegram_families = await telegram_family_keys(session)
    unified = await unified_family_keys(session)

    posts = [post async for post in own_seed_posts(session, telegram_families)]

    # The stored videos whose text carries a Telegram link: a few per
    # cent of them, so the filter runs in SQL and only those cross.
    video_snippet = YtRawVideo.payload["snippet"]
    video_title = video_snippet["title"].astext
    video_description = video_snippet["description"].astext
    rows = await session.stream(
        select(
            YtRawVideo.channel_id,
            # The title and the description as one text.
            func.concat_ws(" ", video_title, video_description),
        )
        .where(
            or_(
                video_title.op("~*")(VIDEO_PREFILTER),
                video_description.op("~*")(VIDEO_PREFILTER),
            )
        )
        .order_by(YtRawVideo.channel_id, YtRawVideo.video_id)
        .execution_options(yield_per=_BATCH)
    )
    videos = [
        Video(channel_id=channel_id, text=text)
        async for channel_id, text in rows
        # A video whose payload names no channel is nobody's to read.
        if channel_id
    ]

    # The links each channel's page lists, where its reading holds some.
    links = YtRawChannelLink.links
    link_rows = (
        await session.execute(
            select(YtRawChannelLink.channel_id, links).where(
                func.jsonb_array_length(links) > 0
            )
        )
    ).all()
    yt_links = {channel_id: list(listed) for channel_id, listed in link_rows}

    return Inventory(
        tg_usernames=usernames,
        tg_titles=titles,
        tg_descriptions=descriptions,
        yt_handles=yt_handles,
        yt_titles=yt_titles,
        yt_descriptions=yt_descriptions,
        yt_known=answers,
        tg_channels=frozenset(known),
        tg_linked_to=linked_to,
        tg_posts=posts,
        yt_videos=videos,
        family_of=unified,
        yt_links=yt_links,
    )


# --- storing ---------------------------------------------------------------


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
    full description coverage and one that proposed four over none are
    different results, and only the denominator says which happened.
    """
    run = CrossAffiliationRun(
        min_token_length=thresholds.min_token_length,
        max_token_channels=thresholds.max_token_channels,
        min_token_coverage=thresholds.min_token_coverage,
        min_link_posts=thresholds.min_link_posts,
        min_link_days=thresholds.min_link_days,
        min_link_share=thresholds.min_link_share,
        min_videos=thresholds.min_videos,
        weight_description=weights.description,
        weight_same_handle=weights.same_handle,
        weight_title=weights.title,
        weight_token=weights.token,
        weight_links=weights.links,
        weight_videos=weights.videos,
        tg_channels=detection.tg_channels,
        tg_with_description=detection.tg_with_description,
        yt_channels=detection.yt_channels,
        yt_with_payload=detection.yt_with_payload,
        yt_with_description=detection.yt_with_description,
        posts_linking=detection.posts_linking,
        posts_naming_no_channel=detection.posts_naming_no_channel,
        refs_outside_inventory=detection.refs_outside_inventory,
        videos_read=detection.videos_read,
    )
    session.add(run)
    await session.flush()
    return run.id


async def upsert_candidates(
    session: AsyncSession, candidates: Iterable[Candidate], *, run_id: int
) -> int:
    """Insert new pairs, refresh the measurement of known ones.

    The decision columns are deliberately absent from the update set.
    Re-running detection — under a different threshold, after a refresh —
    must refresh the score and the evidence while leaving every
    confirmation and rejection exactly where it was. That is what makes a
    threshold cheap to re-try: it can never cost a review already done.

    Evidence columns *are* overwritten, nulls included: a signal that no
    longer fires under the new thresholds must stop claiming it did.
    """
    rows = [
        {
            "tg_channel_id": candidate.pair[0],
            "yt_channel_id": candidate.pair[1],
            "score": candidate.score,
            "run_id": run_id,
            "description_direction": candidate.description_direction,
            "youtube_link_place": candidate.youtube_link_place,
            "same_handle": candidate.same_handle,
            "same_title": candidate.same_title,
            "shared_token": candidate.shared_token,
            "shared_token_field": candidate.shared_token_field,
            "shared_token_shared": candidate.shared_token_shared,
            "shared_token_coverage": candidate.shared_token_coverage,
            "shared_token_tg_channels": candidate.shared_token_tg_channels,
            "shared_token_yt_channels": candidate.shared_token_yt_channels,
            "link_posts": candidate.link_posts,
            "link_days": candidate.link_days,
            "link_share": candidate.link_share,
            "video_count": candidate.video_count,
            "video_chat_count": candidate.video_chat_count,
        }
        for candidate in candidates
    ]
    if not rows:
        return 0

    statement = insert(CrossAffiliationCandidate).values(rows)
    await session.execute(
        statement.on_conflict_do_update(
            index_elements=[
                CrossAffiliationCandidate.tg_channel_id,
                CrossAffiliationCandidate.yt_channel_id,
            ],
            set_={
                name: getattr(statement.excluded, name)
                for name in rows[0]
                # The pair names the row; the decision is the operator's.
                if name not in ("tg_channel_id", "yt_channel_id")
            },
        )
    )
    return len(rows)


async def remove_unproposed(session: AsyncSession, *, run_id: int) -> None:
    """Remove the pairs that await review, are hidden and the run did not
    propose.

    Both platforms' rule, pair for pair. A hidden pair — no channel of it
    a seed — is never raised, and is stored for the day a side becomes
    one; a pair no signal proposes any more would have nothing to show
    that day, so the run that did not propose it takes it back. What the
    run proposed is what :func:`upsert_candidates` measured for it: every
    proposed pair carries the run's id.

    A shown pair stays on the review list for the operator to decide, and
    a decided row is never removed: a rejection is the record that stops
    the same pair being proposed again.
    """
    await session.execute(
        delete(CrossAffiliationCandidate).where(
            CrossAffiliationCandidate.decision == AffiliationDecision.PENDING,
            func.not_(a_seed_on_a_side()),
            CrossAffiliationCandidate.run_id.is_distinct_from(run_id),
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
    anything needing to be recomputed. One no signal proposes any more is
    removed by the run that left it out (:func:`remove_unproposed`).

    The joins to the YouTube side are outer on purpose: a pair may name a
    channel the inventory does not hold, and it prints its id alone.
    """
    telegram = aliased(Channel)
    youtube = aliased(YtChannel)
    raw = aliased(YtRawChannel)
    query = (
        select(
            CrossAffiliationCandidate,
            telegram,
            youtube,
            raw.payload["snippet"]["title"].astext,
            func.ltrim(raw.payload["snippet"]["customUrl"].astext, "@"),
        )
        .join(
            telegram,
            telegram.tg_id == CrossAffiliationCandidate.tg_channel_id,
        )
        .outerjoin(
            youtube,
            youtube.channel_id == CrossAffiliationCandidate.yt_channel_id,
        )
        .outerjoin(
            raw, raw.channel_id == CrossAffiliationCandidate.yt_channel_id
        )
    )
    if not include_decided:
        query = query.where(
            CrossAffiliationCandidate.decision == AffiliationDecision.PENDING
        )
    if seeds_only:
        query = query.where(a_seed_on_a_side())
    # Ties break on the pair, so a bounded run is reproducible rather
    # than dependent on physical row order.
    query = query.order_by(
        CrossAffiliationCandidate.score.desc(),
        CrossAffiliationCandidate.tg_channel_id,
        CrossAffiliationCandidate.yt_channel_id,
    )
    if limit is not None:
        query = query.limit(limit)

    return [
        CandidateRow(
            tg_channel_id=candidate.tg_channel_id,
            yt_channel_id=candidate.yt_channel_id,
            score=candidate.score,
            decision=candidate.decision,
            username_tg=channel.username,
            title_tg=channel.title,
            status_tg=channel.status,
            title_yt=title_yt,
            handle_yt=handle_yt,
            status_yt=record.status if record is not None else None,
            description_direction=(
                candidate.description_direction.value
                if candidate.description_direction is not None
                else None
            ),
            youtube_link_place=(
                candidate.youtube_link_place.value
                if candidate.youtube_link_place is not None
                else None
            ),
            same_handle=candidate.same_handle,
            same_title=candidate.same_title,
            shared_token=candidate.shared_token,
            shared_token_field=(
                candidate.shared_token_field.value
                if candidate.shared_token_field is not None
                else None
            ),
            shared_token_shared=candidate.shared_token_shared,
            shared_token_coverage=candidate.shared_token_coverage,
            shared_token_tg_channels=candidate.shared_token_tg_channels,
            shared_token_yt_channels=candidate.shared_token_yt_channels,
            link_posts=candidate.link_posts,
            link_days=candidate.link_days,
            link_share=candidate.link_share,
            video_count=candidate.video_count,
            video_chat_count=candidate.video_chat_count,
        )
        for candidate, channel, record, title_yt, handle_yt in (
            await session.execute(query)
        ).all()
    ]


async def count_shown_pending(session: AsyncSession) -> int:
    """How many pairs the review list currently shows.

    Asked before any prompting: the confirmation is informed or it is
    theater, and an empty list has nothing to confirm.
    """
    return int(
        await session.scalar(
            select(func.count())
            .select_from(CrossAffiliationCandidate)
            .where(shown_pending())
        )
        or 0
    )


async def reject_all(session: AsyncSession, *, note: str | None = None) -> int:
    """Reject every pair the review list shows, as one decision.

    Both platforms' move: when a detection run proposes far more noise
    than families, the operator's answer is one statement clearing the
    list, not a threshold change and not a review per pair. Everything the
    list does not show — hidden pairs on which neither channel is a seed,
    every decided pair — is left exactly as it was, and the rejection
    stays pair-scoped, so a later run's new proposals are new questions.

    Returns how many pairs were rejected, counted before the update rather
    than off its row count: the typed result of an ``update`` carries no
    count to read, and the number is the command's whole point.
    """
    count = await count_shown_pending(session)
    if not count:
        return 0
    await session.execute(
        update(CrossAffiliationCandidate)
        .where(shown_pending())
        .values(
            decision=AffiliationDecision.REJECTED,
            decided_at=datetime.now(UTC),
            decision_note=note if note is not None else "--reject-all",
        )
    )
    return count


# --- decisions -------------------------------------------------------------


async def confirm_affiliation(
    session: AsyncSession, pair: Pair, *, note: str | None = None
) -> Pair:
    """Record that a Telegram channel and a YouTube one share an author.

    The one way a family grows across the platforms, and it runs in the
    caller's transaction. A pair whose YouTube channel has no record gets
    it one first: a ``candidate`` — the status detection gives a channel
    it has not reviewed — under the discovery source that names a
    confirmed pair across the platforms, so that the review queues see a
    channel a confirmation vouched for. An existing record is left
    exactly as it is: review, provenance and first-seen date.

    The Telegram channel must be held: its id is what the row hangs on,
    and nothing creates it.
    """
    tg_channel_id, yt_channel_id = pair
    if await session.get(Channel, tg_channel_id) is None:
        raise ValueError(
            f"Telegram channel {tg_channel_id} is not in the inventory"
        )

    await create_channels(
        session, [yt_channel_id], discovered_via=YtDiscoverySource.AFFILIATION
    )
    await _record_decision(
        session, pair=pair, decision=AffiliationDecision.CONFIRMED, note=note
    )
    return pair


async def reject_affiliation(
    session: AsyncSession, pair: Pair, *, note: str | None = None
) -> Pair:
    """Record that the two channels do not share an author.

    The row is what stops the same pair being proposed at every
    subsequent run, which is the only reason a rejection is stored — so it
    is kept and never deleted. It says "this pair is not evidence", not
    "these two are not family": if other confirmed pairs connect them
    anyway, they stay in one family. A channel the inventory does not hold
    gets no record from it.
    """
    await _record_decision(
        session, pair=pair, decision=AffiliationDecision.REJECTED, note=note
    )
    return pair


async def withdraw_affiliation(session: AsyncSession, pair: Pair) -> Pair:
    """Undo a decision: the pair goes back to awaiting review.

    The family needs nothing done. It is the connected components of the
    confirmed pairs of all three tables, so removing one either changes
    nothing — because another chain still connects the two — or parts a
    Telegram family and a YouTube one in exactly the place the withdrawn
    pair was holding them together.

    The pair's offer goes with the decision: its live offer is marked
    withdrawn, so the next unattended detection raises the pair again and
    a new card follows. The row stays as a record, and the card already
    in the chat stays as sent. The record a confirmation created stays
    too: a channel is never unmade by a pair's.
    """
    tg_channel_id, yt_channel_id = pair

    await session.execute(
        update(CrossAffiliationCandidate)
        .where(
            CrossAffiliationCandidate.tg_channel_id == tg_channel_id,
            CrossAffiliationCandidate.yt_channel_id == yt_channel_id,
        )
        .values(
            decision=AffiliationDecision.PENDING,
            decided_at=None,
            decision_note=None,
        )
    )
    await session.execute(
        update(CrossAffiliationOffer)
        .where(
            CrossAffiliationOffer.tg_channel_id == tg_channel_id,
            CrossAffiliationOffer.yt_channel_id == yt_channel_id,
            CrossAffiliationOffer.withdrawn_at.is_(None),
        )
        .values(withdrawn_at=datetime.now(UTC))
    )
    return pair


async def _record_decision(
    session: AsyncSession,
    *,
    pair: Pair,
    decision: AffiliationDecision,
    note: str | None,
) -> None:
    """Write the review outcome onto the candidate, creating it if new.

    A pair no signal ever proposed is still recordable — the operator may
    simply know two channels share an author. Such a row is marked as
    having come from the operator rather than from a signal, so "how much
    did detection actually catch" stays answerable.
    """
    statement = insert(CrossAffiliationCandidate).values(
        [
            {
                "tg_channel_id": pair[0],
                "yt_channel_id": pair[1],
                "score": 0.0,
                "origin": CandidateOrigin.OPERATOR,
                "decision": decision,
                "decided_at": datetime.now(UTC),
                "decision_note": note,
            }
        ]
    )
    await session.execute(
        statement.on_conflict_do_update(
            index_elements=[
                CrossAffiliationCandidate.tg_channel_id,
                CrossAffiliationCandidate.yt_channel_id,
            ],
            set_={
                "decision": statement.excluded.decision,
                "decided_at": statement.excluded.decided_at,
                "decision_note": statement.excluded.decision_note,
            },
        )
    )
