"""Both platforms' channels, stored videos and shared constants, for the
tests of the pairs across the platforms.

Telegram's posts are `tglinks`'. Every channel, post, id and handle is
invented: Telegram ids are small numbers no channel has, usernames read
``fake_…``, and YouTube ids read ``UCfake_channel_…``.
"""

from collections.abc import Iterable, Mapping
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import text
from tglinks import post
from ytfakes import channel_id, channel_resource, video_id

from itgraph.affiliation.detect import Candidate, Detection
from itgraph.affiliation.signals import Thresholds, Weights
from itgraph.db import affiliation_offers as cross
from itgraph.db.affiliation import (
    record_run,
    remove_unproposed,
    unified_family_keys,
    upsert_candidates,
)
from itgraph.db.models import (
    AffiliationDecision,
    ChannelKind,
    ChannelStatus,
    DiscoverySource,
    RejectReason,
    YtChannel,
    YtChannelKind,
    YtDiscoveryPath,
    YtLang,
    YtLookupKind,
    YtRawVideo,
    YtRejectReason,
)
from itgraph.db.session import Database
from itgraph.db.tg_channels import (
    DiscoveredChannel,
    link_discussion_chat,
    mark_channel,
    upsert_channels,
)
from itgraph.db.yt_channels import Review, create_channels, store_payloads
from itgraph.db.yt_channels import mark_channel as mark_youtube
from itgraph.db.yt_lookups import store_lookups

NOW = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)

# Four Telegram channels and three YouTube ones.
A, B, C, D = 1001, 1002, 1003, 1004
X1, X2, X3 = (channel_id(number) for number in (1, 2, 3))
# A channel the inventory does not hold: nothing makes its record but a
# confirmation.
OUTSIDE = channel_id(9)
SEED, CANDIDATE = ChannelStatus.SEED, ChannelStatus.CANDIDATE
CONFIRMED = AffiliationDecision.CONFIRMED


def proposed(
    pair: tuple[int, str], score: float = 0.5, **evidence: Any
) -> Candidate:
    return Candidate(pair=pair, score=score, **evidence)


def linking_posts(count: int, handle: str) -> list[dict[str, Any]]:
    """Own posts linking a YouTube handle by it, one a day from January
    1st, 2026."""
    return [
        post(
            number,
            f"https://www.youtube.com/@{handle}",
            date=f"2026-01-{number:02d}T09:00:00+00:00",
        )
        for number in range(1, count + 1)
    ]


def a_video(
    number: int, channel: str, *, title: str = "", description: str = ""
) -> YtRawVideo:
    return YtRawVideo(
        video_id=video_id(number),
        payload={
            "snippet": {
                "title": title,
                "description": description,
                "channelId": channel,
            }
        },
        fetched_at=NOW,
        discovered_at=NOW,
        discovered_via=YtDiscoveryPath.FIRST,
        due_at=None,
    )


def a_payload(
    number: int,
    *,
    handle: str,
    title: str,
    description: str = "",
    language: str | None = None,
) -> dict[str, Any]:
    """A stored channel payload naming its handle, its title and its
    description, in ``language`` where one is named."""
    payload = channel_resource(
        number, handle=handle, title=title, language=language
    )
    payload["snippet"]["description"] = description
    return payload


async def youtube(
    database: Database,
    *reviews: tuple[str, ChannelStatus],
    payloads: Mapping[str, dict[str, Any]] | None = None,
) -> None:
    """YouTube channels reviewed to the statuses named, with the stored
    payloads ``payloads`` gives, by id."""
    async with database.session() as session:
        await create_channels(session, [channel for channel, _ in reviews])
        if payloads:
            await store_payloads(session, dict(payloads), fetched_at=NOW)
        for channel, status in reviews:
            if status is CANDIDATE:
                continue
            record = await session.get(YtChannel, channel)
            assert record is not None
            record.status = status
            if status is SEED:
                # A seed is labelled, the inventory's check insists on it.
                record.kind = YtChannelKind.PERSONAL
                record.lang = YtLang.EN


async def telegram(
    database: Database,
    *channels: tuple[int, str, str, ChannelStatus],
) -> None:
    """Telegram channels with the username and the title named, reviewed
    to the status named: ``(tg_id, username, title, status)``."""
    async with database.session() as session:
        await upsert_channels(
            session,
            [
                DiscoveredChannel(tg_id, username, title, False)
                for tg_id, username, title, _ in channels
            ],
            discovered_via=DiscoverySource.OWN_SUBSCRIPTIONS,
        )
        for tg_id, _, _, status in channels:
            await mark_channel(
                session,
                tg_id,
                status=status,
                kind=ChannelKind.PERSONAL if status is SEED else None,
                reject_reason=(
                    RejectReason.NOT_IT
                    if status is ChannelStatus.REJECTED
                    else None
                ),
            )


async def discussion_chat(
    database: Database, *, parent: int, tg_id: int, username: str
) -> None:
    """A channel's discussion chat, by the two steps it takes."""
    async with database.session() as session:
        await link_discussion_chat(
            session,
            parent_tg_id=parent,
            chat=DiscoveredChannel(tg_id, username, "A chat", True),
        )


async def a_lookup(database: Database, *, days_ago: int) -> None:
    """A stored lookup naming the ``fakepodcast`` handle, answered
    ``days_ago`` days ago with a channel the inventory does not hold."""
    async with database.session() as session:
        await store_lookups(
            session,
            {(YtLookupKind.HANDLE, "fakepodcast"): OUTSIDE},
            fetched_at=datetime.now(UTC) - timedelta(days=days_ago),
        )


def a_detection() -> Detection:
    """A run's coverage with nothing read: what stores a run's candidates
    on their own."""
    return Detection(
        candidates=[],
        tg_channels=4,
        tg_with_username=4,
        tg_with_title=4,
        tg_with_description=1,
        yt_channels=4,
        yt_with_payload=4,
        yt_with_handle=4,
        yt_with_title=4,
        yt_with_description=1,
        posts_linking=0,
        posts_naming_no_channel=0,
        refs_outside_inventory=0,
        videos_read=0,
    )


async def store(
    database: Database,
    candidates: Iterable[Candidate],
    thresholds: Thresholds | None = None,
    *,
    remove: bool = True,
) -> int:
    """One run as ``affiliation/run.py`` writes it: the run, the
    candidates, and what the run takes back."""
    async with database.session() as session:
        run_id = await record_run(
            session,
            a_detection(),
            thresholds=thresholds or Thresholds(),
            weights=Weights(),
        )
        await upsert_candidates(session, candidates, run_id=run_id)
        if remove:
            await remove_unproposed(session, run_id=run_id)
        return run_id


async def stored(database: Database) -> dict[tuple[int, str], str]:
    """Each stored pair with its decision."""
    async with database.session() as session:
        rows = await session.execute(
            text(
                "SELECT tg_channel_id, yt_channel_id, decision::text"
                " FROM affiliation_candidates"
            )
        )
        return {
            (tg_id, yt_id): decision for tg_id, yt_id, decision in rows.all()
        }


async def records(database: Database) -> dict[str, tuple[str, str]]:
    """Each YouTube record with its status and where it came from."""
    async with database.session() as session:
        rows = await session.execute(
            text(
                "SELECT channel_id, status::text, discovered_via::text"
                " FROM yt_channels"
            )
        )
        return {
            channel: (status, source) for channel, status, source in rows.all()
        }


# --- the offers ----------------------------------------------------------

# The message a pair's card went under; the candidate's card under it
# goes as the next one.
MESSAGE = 7001


async def raising(database: Database) -> list[cross.Raised]:
    """What the raising raises now."""
    async with database.session() as session:
        return list(await cross.raise_offers(session))


async def offered(
    database: Database,
    pair: tuple[int, str],
    score: float = 0.9,
    *,
    sent: bool = True,
    **evidence: Any,
) -> int:
    """One pair stored as a run leaves it — with the signals ``evidence``
    measures — and raised, its card sent — or left for the bot to claim
    where ``sent`` is false. The offer's id."""
    await store(database, [proposed(pair, score, **evidence)])
    [only] = await raising(database)
    if sent:
        async with database.session() as session:
            await cross.mark_card_sent(
                session, only.id, at=NOW, message_id=MESSAGE
            )
    return only.id


async def offered_row(database: Database, offer_id: int) -> dict[str, Any]:
    """An offer's row as stored."""
    async with database.session() as session:
        rows = await session.execute(
            text("SELECT * FROM affiliation_offers WHERE id = :id"),
            {"id": offer_id},
        )
        return dict(rows.mappings().one())


async def keys(database: Database) -> dict[str, str]:
    """Each channel in a family with its family's key."""
    async with database.session() as session:
        return await unified_family_keys(session)


async def reviewed_on(
    database: Database,
    offer_id: int,
    platform: cross.Platform,
    channel: int | str,
    status: ChannelStatus = SEED,
    *,
    reason: RejectReason | YtRejectReason | None = None,
) -> None:
    """«Да» on the pair's card; the candidate's card asked for ``channel``
    — of ``platform`` — and sent under the pair's; and the channel's review
    decided on it: a seed of kind media where ``status`` is a seed, a
    rejection for ``reason`` where it is one."""
    seed = status is SEED
    async with database.session() as session:
        await cross.record_decision(session, offer_id, decision=CONFIRMED)
        await cross.start_review(
            session, offer_id, platform=platform, channel_id=channel
        )
        await cross.mark_review_sent(
            session,
            offer_id,
            platform=platform,
            at=NOW,
            message_id=MESSAGE + 1,
        )
        if platform == "tg":
            await cross.record_telegram_review(
                session,
                offer_id,
                status=status,
                kind=ChannelKind.MEDIA if seed else None,
                reason=reason if isinstance(reason, RejectReason) else None,
            )
        else:
            await cross.record_youtube_review(
                session,
                offer_id,
                status=status,
                kind=YtChannelKind.MEDIA if seed else None,
                language=YtLang.EN if seed else None,
                reason=reason if isinstance(reason, YtRejectReason) else None,
            )


async def marked_a_seed(database: Database, channel: str) -> None:
    """What `itgraph yt mark` writes for a YouTube seed: personal,
    English, reviewed at that moment."""
    async with database.session() as session:
        await mark_youtube(
            session,
            channel,
            Review(status=SEED, kind=YtChannelKind.PERSONAL, lang=YtLang.EN),
        )


async def youtube_review(database: Database, channel: str) -> tuple[Any, ...]:
    """A YouTube channel's review as stored: status, kind, language, and
    whether it was reviewed."""
    async with database.session() as session:
        row = await session.execute(
            text(
                "SELECT status::text, kind::text, lang::text,"
                " reviewed_at IS NOT NULL FROM yt_channels"
                " WHERE channel_id = :id"
            ),
            {"id": channel},
        )
        return tuple(row.one())


async def telegram_review(database: Database, tg_id: int) -> tuple[Any, ...]:
    """A Telegram channel's review as stored: status, kind, and whether it
    was reviewed."""
    async with database.session() as session:
        row = await session.execute(
            text(
                "SELECT status::text, kind::text, reviewed_at IS NOT NULL"
                " FROM tg_channels WHERE tg_id = :id"
            ),
            {"id": tg_id},
        )
        return tuple(row.one())
