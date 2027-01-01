"""PostgreSQL-backed bot subscriptions and known private-chat lookup.

Subscription membership, lifecycle, and expiry live in ``bot_subscribers``
so both ``itgraph-bot`` and ``yt-radar`` share one source of truth.
``subscriber`` stays the unkeyed blake2b hash of ``chat_id`` so
``yt_radar_deliveries`` keeps its existing key unchanged.

``bot_known_chats`` records ``(chat_id, lowercased username, seen_at)`` on
private-chat updates so the admin can add subscribers by ``@username``
among users who have interacted with the bot. Query text and links to
``bot_search_trials`` are never stored here.
"""

import hashlib
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import and_, or_, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from itgraph.db.models import (
    BotKnownChat,
    BotSubscriber,
    YtRadarDelivery,
    YtRadarDeliveryOutcome,
)

__all__ = [
    "MSK",
    "KnownChat",
    "SubscriberView",
    "active_filter",
    "active_subscriber_chat_ids",
    "bootstrap_subscribers",
    "close_inactive_radar_copies",
    "compute_expires_at",
    "due_expiry_notices",
    "due_last_day_notices",
    "ensure_unlimited_subscription",
    "get_subscriber",
    "grant_subscription",
    "is_active_subscriber",
    "last_active_date",
    "list_active_subscribers",
    "lookup_username",
    "mark_expired_notified",
    "mark_last_day_notified",
    "normalize_username",
    "radar_eligible_filter",
    "radar_subscribers",
    "revoke_subscription",
    "set_duration",
    "set_subscriber_username",
    "subscriber_key",
    "upsert_known_chat",
]

MSK = ZoneInfo("Europe/Moscow")
LAST_DAY_NOTICE_HOUR = 10


def subscriber_key(chat_id: int) -> str:
    """A subscriber's key: blake2b of the chat id, sixteen bytes as hex."""
    return hashlib.blake2b(str(chat_id).encode(), digest_size=16).hexdigest()


def normalize_username(username: str | None) -> str | None:
    """Strip whitespace and leading ``@`` and lowercase; ``None`` if blank."""
    if username is None:
        return None
    cleaned = username.strip().lstrip("@").lower()
    return cleaned or None


def active_filter(now: datetime) -> Any:
    """SQL predicate for entitled (non-revoked, non-expired) subscribers."""
    return and_(
        BotSubscriber.chat_id.is_not(None),
        BotSubscriber.revoked_at.is_(None),
        or_(
            BotSubscriber.expires_at.is_(None),
            BotSubscriber.expires_at > now,
        ),
    )


def radar_eligible_filter(now: datetime) -> Any:
    """SQL predicate for subscribers eligible to receive radar copies.

    An active subscriber who has started, whom Telegram has not said
    blocked the bot, and who has not turned the hot topics off. The
    notices of a subscription's last day and expiry do not read it: they
    reach a subscriber who turned the alerts off as well.
    """
    return and_(
        active_filter(now),
        BotSubscriber.started_at.is_not(None),
        BotSubscriber.stopped_at.is_(None),
        BotSubscriber.hot_topics_off_at.is_(None),
    )


def compute_expires_at(
    days: int,
    *,
    now: datetime,
    current_expires_at: datetime | None = None,
    zone: str = "Europe/Moscow",
) -> datetime:
    """Compute the UTC ``00:00`` boundary after ``days`` full days in ``zone``.

    Extending an active dated subscription adds ``days`` past its current
    expiry boundary. Setting days on a new, unlimited, or expired
    subscription grants the remainder of today plus ``days`` full calendar
    days, so even ``days=1`` late at night leaves a full day for the
    ``10:00`` warning and ``00:00`` expiry notice.
    """
    if days < 1:
        raise ValueError("days must be at least 1")
    tz = ZoneInfo(zone)
    if current_expires_at is not None and current_expires_at > now:
        boundary = current_expires_at.astimezone(tz).date() + timedelta(
            days=days
        )
    else:
        boundary = now.astimezone(tz).date() + timedelta(days=days + 1)
    return datetime.combine(boundary, time(0, 0), tzinfo=tz).astimezone(UTC)


def last_active_date(
    expires_at: datetime, *, zone: str = "Europe/Moscow"
) -> date:
    """Last active calendar day (inclusive) in ``zone`` for ``expires_at``."""
    return (
        expires_at.astimezone(ZoneInfo(zone)) - timedelta(microseconds=1)
    ).date()


@dataclass(frozen=True, slots=True)
class SubscriberView:
    """Snapshot of one ``bot_subscribers`` row."""

    subscriber: str
    chat_id: int
    username: str | None
    added_at: datetime
    started_at: datetime | None
    stopped_at: datetime | None
    hot_topics_off_at: datetime | None
    expires_at: datetime | None
    revoked_at: datetime | None
    last_day_notified_at: datetime | None
    expired_notified_at: datetime | None

    def is_active(self, now: datetime) -> bool:
        return self.revoked_at is None and (
            self.expires_at is None or self.expires_at > now
        )


@dataclass(frozen=True, slots=True)
class KnownChat:
    """One private chat seen by the bot."""

    chat_id: int
    username: str | None
    seen_at: datetime


def _to_view(row: BotSubscriber) -> SubscriberView:
    assert row.chat_id is not None
    return SubscriberView(
        subscriber=row.subscriber,
        chat_id=row.chat_id,
        username=row.username,
        added_at=row.added_at,
        started_at=row.started_at,
        stopped_at=row.stopped_at,
        hot_topics_off_at=row.hot_topics_off_at,
        expires_at=row.expires_at,
        revoked_at=row.revoked_at,
        last_day_notified_at=row.last_day_notified_at,
        expired_notified_at=row.expired_notified_at,
    )


async def bootstrap_subscribers(
    session: AsyncSession, chat_ids: Sequence[int], *, at: datetime
) -> int:
    """Idempotently backfill legacy ``BOT_SUBSCRIBER_IDS`` into Postgres.

    - Hash-only legacy rows (``chat_id IS NULL``) receive ``chat_id``,
      keeping ``started_at`` / ``stopped_at`` and unlimited expiry.
    - Missing IDs are inserted as unstarted, unlimited active rows.
    - Rows that already have ``chat_id`` populated are untouched (even if
      revoked or expired), so restarts never undo admin changes.
    """
    touched = 0
    for chat_id in chat_ids:
        stmt = (
            pg_insert(BotSubscriber)
            .values(
                subscriber=subscriber_key(chat_id),
                chat_id=chat_id,
                added_at=at,
                started_at=None,
                stopped_at=None,
                expires_at=None,
                revoked_at=None,
            )
            .on_conflict_do_update(
                index_elements=[BotSubscriber.subscriber],
                set_={"chat_id": chat_id},
                where=BotSubscriber.chat_id.is_(None),
            )
            .returning(BotSubscriber.subscriber)
        )
        if await session.scalar(stmt) is not None:
            touched += 1
    return touched


async def upsert_known_chat(
    session: AsyncSession,
    *,
    chat_id: int,
    username: str | None,
    at: datetime,
) -> None:
    """Record a private chat interaction and refresh subscriber username."""
    normalized = normalize_username(username)
    await session.execute(
        pg_insert(BotKnownChat)
        .values(chat_id=chat_id, username=normalized, seen_at=at)
        .on_conflict_do_update(
            index_elements=[BotKnownChat.chat_id],
            set_={"username": normalized, "seen_at": at},
        )
    )
    await session.execute(
        update(BotSubscriber)
        .where(BotSubscriber.chat_id == chat_id)
        .values(username=normalized)
    )


async def set_subscriber_username(
    session: AsyncSession,
    *,
    chat_id: int,
    username: str | None,
) -> str | None:
    """Update ``bot_subscribers.username`` alone, leaving ``bot_known_chats`` untouched."""
    normalized = normalize_username(username)
    await session.execute(
        update(BotSubscriber)
        .where(BotSubscriber.chat_id == chat_id)
        .values(username=normalized)
    )
    return normalized


async def lookup_username(
    session: AsyncSession, username: str
) -> list[KnownChat]:
    """Find private chats matching ``username`` case-insensitively."""
    normalized = normalize_username(username)
    if normalized is None:
        return []
    rows = await session.scalars(
        select(BotKnownChat)
        .where(BotKnownChat.username == normalized)
        .order_by(BotKnownChat.seen_at.desc(), BotKnownChat.chat_id.asc())
    )
    return [
        KnownChat(chat_id=r.chat_id, username=r.username, seen_at=r.seen_at)
        for r in rows
    ]


async def is_active_subscriber(
    session: AsyncSession, chat_id: int, *, now: datetime
) -> bool:
    """Whether ``chat_id`` currently holds an active, non-expired subscription."""
    found = await session.scalar(
        select(BotSubscriber.subscriber).where(
            BotSubscriber.chat_id == chat_id,
            active_filter(now),
        )
    )
    return found is not None


async def active_subscriber_chat_ids(
    session: AsyncSession, *, now: datetime
) -> list[int]:
    """All chat IDs currently holding an active, non-expired subscription."""
    rows = await session.scalars(
        select(BotSubscriber.chat_id)
        .where(active_filter(now))
        .order_by(BotSubscriber.chat_id)
    )
    return [cid for cid in rows if cid is not None]


async def list_active_subscribers(
    session: AsyncSession, *, now: datetime
) -> list[SubscriberView]:
    """Every active, non-expired subscriber, oldest added first."""
    rows = await session.scalars(
        select(BotSubscriber)
        .where(active_filter(now))
        .order_by(BotSubscriber.added_at.asc(), BotSubscriber.chat_id.asc())
    )
    return [_to_view(row) for row in rows]


async def radar_subscribers(
    session: AsyncSession, *, now: datetime
) -> list[SubscriberView]:
    """Every active, started, unblocked subscriber who takes radar DMs."""
    rows = await session.scalars(
        select(BotSubscriber).where(radar_eligible_filter(now))
    )
    return [_to_view(row) for row in rows]


async def get_subscriber(
    session: AsyncSession, chat_id: int
) -> SubscriberView | None:
    """Return the subscriber row for ``chat_id`` (active or not), if any."""
    row = await session.scalar(
        select(BotSubscriber).where(BotSubscriber.chat_id == chat_id)
    )
    return _to_view(row) if row is not None else None


async def _known_username(session: AsyncSession, chat_id: int) -> str | None:
    return await session.scalar(
        select(BotKnownChat.username).where(BotKnownChat.chat_id == chat_id)
    )


async def grant_subscription(
    session: AsyncSession,
    *,
    chat_id: int,
    username: str | None = None,
    days: int | None = None,
    at: datetime,
    zone: str = "Europe/Moscow",
) -> SubscriberView:
    """Create or renew a subscription for ``chat_id``.

    ``days=None`` grants an unlimited subscription. Passing ``days >= 1``
    computes ``expires_at`` relative to any currently active expiry (when
    extending) or from today in ``zone``. Clears revocation and notice
    markers while preserving ``started_at`` and ``stopped_at``.
    """
    existing = await session.scalar(
        select(BotSubscriber).where(
            BotSubscriber.subscriber == subscriber_key(chat_id)
        )
    )
    resolved_username = (
        normalize_username(username)
        if username is not None
        else await _known_username(session, chat_id)
    )
    current_expiry = (
        existing.expires_at
        if existing is not None and existing.revoked_at is None
        else None
    )
    expires_at = (
        compute_expires_at(
            days, now=at, current_expires_at=current_expiry, zone=zone
        )
        if days is not None
        else None
    )
    if existing is None:
        row = BotSubscriber(
            subscriber=subscriber_key(chat_id),
            chat_id=chat_id,
            username=resolved_username,
            added_at=at,
            started_at=None,
            stopped_at=None,
            expires_at=expires_at,
            revoked_at=None,
            last_day_notified_at=None,
            expired_notified_at=None,
        )
        session.add(row)
        await session.flush()
        return _to_view(row)

    existing.chat_id = chat_id
    if resolved_username is not None:
        existing.username = resolved_username
    existing.expires_at = expires_at
    existing.revoked_at = None
    existing.last_day_notified_at = None
    existing.expired_notified_at = None
    await session.flush()
    return _to_view(existing)


async def ensure_unlimited_subscription(
    session: AsyncSession,
    *,
    chat_id: int,
    username: str | None = None,
    at: datetime,
) -> tuple[SubscriberView, bool]:
    """Activate an unlimited subscription unless one is already active.

    Returns ``(view, created_or_reactivated)``. An already-active row
    keeps its existing term untouched.
    """
    existing = await session.scalar(
        select(BotSubscriber).where(
            BotSubscriber.subscriber == subscriber_key(chat_id)
        )
    )
    if (
        existing is not None
        and existing.chat_id is not None
        and existing.revoked_at is None
        and (existing.expires_at is None or existing.expires_at > at)
    ):
        return _to_view(existing), False
    view = await grant_subscription(
        session, chat_id=chat_id, username=username, days=None, at=at
    )
    return view, True


async def set_duration(
    session: AsyncSession,
    *,
    chat_id: int,
    days: int | None,
    now: datetime,
    zone: str = "Europe/Moscow",
) -> SubscriberView | None:
    """Update an active subscriber's term (``None`` = unlimited, or extend)."""
    row = await session.scalar(
        select(BotSubscriber).where(
            BotSubscriber.chat_id == chat_id,
            active_filter(now),
        )
    )
    if row is None:
        return None
    if days is None:
        row.expires_at = None
    else:
        row.expires_at = compute_expires_at(
            days, now=now, current_expires_at=row.expires_at, zone=zone
        )
    row.last_day_notified_at = None
    row.expired_notified_at = None
    await session.flush()
    return _to_view(row)


async def revoke_subscription(
    session: AsyncSession, *, chat_id: int, at: datetime
) -> tuple[SubscriberView, int] | None:
    """Manually revoke an active subscription and close undelivered copies."""
    row = await session.scalar(
        select(BotSubscriber).where(
            BotSubscriber.chat_id == chat_id,
            active_filter(at),
        )
    )
    if row is None:
        return None
    row.revoked_at = at
    closed = await session.execute(
        update(YtRadarDelivery)
        .where(
            YtRadarDelivery.subscriber == row.subscriber,
            YtRadarDelivery.delivered_at.is_(None),
        )
        .values(delivered_at=at, outcome=YtRadarDeliveryOutcome.CLOSED)
        .returning(YtRadarDelivery.video_id)
    )
    await session.flush()
    return _to_view(row), len(closed.all())


async def close_inactive_radar_copies(
    session: AsyncSession, *, at: datetime
) -> int:
    """Close undelivered radar copies belonging to revoked/expired rows."""
    inactive = select(BotSubscriber.subscriber).where(
        or_(
            BotSubscriber.revoked_at.is_not(None),
            and_(
                BotSubscriber.expires_at.is_not(None),
                BotSubscriber.expires_at <= at,
            ),
        )
    )
    closed = await session.execute(
        update(YtRadarDelivery)
        .where(
            YtRadarDelivery.delivered_at.is_(None),
            YtRadarDelivery.subscriber.in_(inactive),
        )
        .values(delivered_at=at, outcome=YtRadarDeliveryOutcome.CLOSED)
        .returning(YtRadarDelivery.video_id)
    )
    return len(closed.all())


async def due_last_day_notices(
    session: AsyncSession,
    *,
    now: datetime,
    zone: str = "Europe/Moscow",
) -> list[SubscriberView]:
    """Active dated subscriptions owed their ``10:00`` last-day reminder."""
    tz = ZoneInfo(zone)
    local_now = now.astimezone(tz)
    if local_now.hour < LAST_DAY_NOTICE_HOUR:
        return []
    rows = await session.scalars(
        select(BotSubscriber).where(
            BotSubscriber.chat_id.is_not(None),
            BotSubscriber.revoked_at.is_(None),
            BotSubscriber.expires_at.is_not(None),
            BotSubscriber.expires_at > now,
            BotSubscriber.last_day_notified_at.is_(None),
            BotSubscriber.stopped_at.is_(None),
        )
    )
    due: list[SubscriberView] = []
    for row in rows:
        assert row.expires_at is not None
        if last_active_date(row.expires_at, zone=zone) == local_now.date():
            due.append(_to_view(row))
    return due


async def due_expiry_notices(
    session: AsyncSession, *, now: datetime
) -> list[SubscriberView]:
    """Dated subscriptions past ``expires_at`` owed their expiry DM."""
    rows = await session.scalars(
        select(BotSubscriber).where(
            BotSubscriber.chat_id.is_not(None),
            BotSubscriber.revoked_at.is_(None),
            BotSubscriber.expires_at.is_not(None),
            BotSubscriber.expires_at <= now,
            BotSubscriber.expired_notified_at.is_(None),
            BotSubscriber.stopped_at.is_(None),
        )
    )
    return [_to_view(row) for row in rows]


async def mark_last_day_notified(
    session: AsyncSession,
    *,
    subscriber: str,
    at: datetime,
    blocked: bool = False,
) -> None:
    values: dict[str, Any] = {"last_day_notified_at": at}
    if blocked:
        values["stopped_at"] = at
    await session.execute(
        update(BotSubscriber)
        .where(BotSubscriber.subscriber == subscriber)
        .values(**values)
    )


async def mark_expired_notified(
    session: AsyncSession,
    *,
    subscriber: str,
    at: datetime,
    blocked: bool = False,
) -> None:
    values: dict[str, Any] = {"expired_notified_at": at}
    if blocked:
        values["stopped_at"] = at
    await session.execute(
        update(BotSubscriber)
        .where(BotSubscriber.subscriber == subscriber)
        .values(**values)
    )
