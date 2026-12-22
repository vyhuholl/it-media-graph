"""PostgreSQL helpers for MCP Bearer tokens and daily quota counters.

Raw tokens are generated with 256 bits of entropy (``itg_`` prefix plus
``secrets.token_urlsafe(32)``), returned once to the caller, and stored
only as SHA-256 hex digests in ``mcp_tokens``. No shared hash secret is
needed across ``itgraph-bot`` and ``itgraph-mcp``.

Daily quotas live in ``mcp_usage_days`` keyed by ``(subscriber, msk_day)``
and reset at ``00:00 Europe/Moscow``. No query text or raw token is ever
written here.
"""

import enum
import hashlib
import secrets
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import and_, or_, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from itgraph.db.models import BotSubscriber, McpToken, McpUsageDay

__all__ = [
    "LAST_USED_THROTTLE",
    "MSK",
    "TOKEN_PREFIX",
    "IssuedToken",
    "McpBucket",
    "QuotaState",
    "ResolvedToken",
    "TokenStatus",
    "UsageSummary",
    "active_token_status",
    "generate_token",
    "hash_token",
    "issue_or_rotate_token",
    "msk_day",
    "next_reset_at",
    "record_busy_refusal",
    "record_quota_refusal",
    "resolve_token",
    "spend_quota",
    "today_usage",
    "touch_token",
]

TOKEN_PREFIX = "itg_"
LAST_USED_THROTTLE = timedelta(seconds=60)
MSK = ZoneInfo("Europe/Moscow")


class McpBucket(enum.StrEnum):
    """The three daily quota buckets."""

    VECTOR = "vector"
    TRANSCRIPT = "transcript"
    READ = "read"


_CALL_COLUMNS: dict[McpBucket, str] = {
    McpBucket.VECTOR: "vector_calls",
    McpBucket.TRANSCRIPT: "transcript_calls",
    McpBucket.READ: "read_calls",
}

_REFUSAL_COLUMNS: dict[McpBucket, str] = {
    McpBucket.VECTOR: "vector_refusals",
    McpBucket.TRANSCRIPT: "transcript_refusals",
    McpBucket.READ: "read_refusals",
}


@dataclass(frozen=True, slots=True)
class TokenStatus:
    """Metadata of a subscriber's currently active MCP token."""

    created_at: datetime
    last_used_at: datetime | None


@dataclass(frozen=True, slots=True)
class IssuedToken:
    """Newly issued raw token (shown once) and its creation moment."""

    raw_token: str
    created_at: datetime


@dataclass(frozen=True, slots=True)
class ResolvedToken:
    """Lookup outcome for an unrevoked Bearer token."""

    token_id: int
    subscriber: str
    active: bool
    last_used_at: datetime | None


@dataclass(frozen=True, slots=True)
class QuotaState:
    """Quota snapshot returned in MCP responses and exhaustion errors."""

    bucket: McpBucket
    used: int
    limit: int
    resets_at: datetime


@dataclass(frozen=True, slots=True)
class UsageSummary:
    """Today's MCP call counts shown in the bot menu."""

    day: date
    vector_calls: int
    transcript_calls: int
    read_calls: int


def generate_token() -> str:
    """Generate a high-entropy personal MCP Bearer token."""
    return TOKEN_PREFIX + secrets.token_urlsafe(32)


def hash_token(raw_token: str) -> str:
    """SHA-256 hex digest of a Bearer token (safe for 256-bit random keys)."""
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def msk_day(now: datetime) -> date:
    """Calendar date of ``now`` in ``Europe/Moscow``."""
    return now.astimezone(MSK).date()


def next_reset_at(now: datetime) -> datetime:
    """UTC instant of the next ``00:00 Europe/Moscow`` quota reset."""
    tomorrow = msk_day(now) + timedelta(days=1)
    return datetime.combine(tomorrow, time(0, 0), tzinfo=MSK).astimezone(UTC)


async def active_token_status(
    session: AsyncSession, *, subscriber: str
) -> TokenStatus | None:
    """Return metadata for the subscriber's active token, if any."""
    row = (
        await session.execute(
            select(McpToken.created_at, McpToken.last_used_at).where(
                McpToken.subscriber == subscriber,
                McpToken.revoked_at.is_(None),
            )
        )
    ).one_or_none()
    if row is None:
        return None
    return TokenStatus(
        created_at=row.created_at, last_used_at=row.last_used_at
    )


async def issue_or_rotate_token(
    session: AsyncSession, *, subscriber: str, at: datetime
) -> IssuedToken:
    """Revoke any active token for ``subscriber`` and create a new one."""
    await session.execute(
        update(McpToken)
        .where(
            McpToken.subscriber == subscriber,
            McpToken.revoked_at.is_(None),
        )
        .values(revoked_at=at)
    )
    raw = generate_token()
    session.add(
        McpToken(
            subscriber=subscriber,
            token_hash=hash_token(raw),
            created_at=at,
        )
    )
    await session.flush()
    return IssuedToken(raw_token=raw, created_at=at)


async def resolve_token(
    session: AsyncSession, *, raw_token: str, now: datetime
) -> ResolvedToken | None:
    """Resolve an incoming Bearer token and check linked subscription state.

    Returns ``None`` when the token is missing or revoked (HTTP 401).
    Returns ``ResolvedToken(..., active=False)`` when the token is valid
    but ``bot_subscribers`` has no active, non-expired row (HTTP 403).
    """
    digest = hash_token(raw_token)
    row = (
        await session.execute(
            select(
                McpToken.id,
                McpToken.subscriber,
                McpToken.last_used_at,
                BotSubscriber.subscriber.label("sub_row"),
                BotSubscriber.revoked_at.label("sub_revoked_at"),
                BotSubscriber.expires_at.label("sub_expires_at"),
            )
            .outerjoin(
                BotSubscriber,
                BotSubscriber.subscriber == McpToken.subscriber,
            )
            .where(
                McpToken.token_hash == digest,
                McpToken.revoked_at.is_(None),
            )
        )
    ).one_or_none()
    if row is None:
        return None
    is_active = (
        row.sub_row is not None
        and row.sub_revoked_at is None
        and (row.sub_expires_at is None or row.sub_expires_at > now)
    )
    return ResolvedToken(
        token_id=row.id,
        subscriber=row.subscriber,
        active=is_active,
        last_used_at=row.last_used_at,
    )


async def touch_token(
    session: AsyncSession,
    *,
    token_id: int,
    last_used_at: datetime | None,
    now: datetime,
) -> None:
    """Update ``last_used_at`` at most once per ``LAST_USED_THROTTLE``."""
    if last_used_at is not None and now - last_used_at < LAST_USED_THROTTLE:
        return
    await session.execute(
        update(McpToken)
        .where(
            McpToken.id == token_id,
            or_(
                McpToken.last_used_at.is_(None),
                McpToken.last_used_at <= now - LAST_USED_THROTTLE,
            ),
        )
        .values(last_used_at=now)
    )


async def spend_quota(
    session: AsyncSession,
    *,
    subscriber: str,
    bucket: McpBucket,
    limit: int,
    now: datetime,
) -> QuotaState | None:
    """Atomically spend one daily unit in ``bucket``.

    Returns the updated ``QuotaState``, or ``None`` when the subscriber is
    already at ``limit`` for the current Moscow day.
    """
    if limit < 1:
        raise ValueError("limit must be at least 1")
    col_name = _CALL_COLUMNS[bucket]
    col: Any = getattr(McpUsageDay, col_name)
    day = msk_day(now)
    used = await session.scalar(
        pg_insert(McpUsageDay)
        .values(
            subscriber=subscriber,
            day=day,
            **{col_name: 1},
            updated_at=now,
        )
        .on_conflict_do_update(
            index_elements=[McpUsageDay.subscriber, McpUsageDay.day],
            set_={col_name: col + 1, "updated_at": now},
            where=col < limit,
        )
        .returning(col)
    )
    if used is None:
        return None
    return QuotaState(
        bucket=bucket,
        used=int(used),
        limit=limit,
        resets_at=next_reset_at(now),
    )


async def record_quota_refusal(
    session: AsyncSession,
    *,
    subscriber: str,
    bucket: McpBucket,
    limit: int,
    now: datetime,
) -> QuotaState:
    """Record a daily-quota refusal and return current ``QuotaState``."""
    call_name = _CALL_COLUMNS[bucket]
    refusal_name = _REFUSAL_COLUMNS[bucket]
    call_col: Any = getattr(McpUsageDay, call_name)
    refusal_col: Any = getattr(McpUsageDay, refusal_name)
    day = msk_day(now)
    used = await session.scalar(
        pg_insert(McpUsageDay)
        .values(
            subscriber=subscriber,
            day=day,
            **{refusal_name: 1},
            updated_at=now,
        )
        .on_conflict_do_update(
            index_elements=[McpUsageDay.subscriber, McpUsageDay.day],
            set_={refusal_name: refusal_col + 1, "updated_at": now},
        )
        .returning(call_col)
    )
    return QuotaState(
        bucket=bucket,
        used=int(used or 0),
        limit=limit,
        resets_at=next_reset_at(now),
    )


async def record_busy_refusal(
    session: AsyncSession, *, subscriber: str, now: datetime
) -> None:
    """Increment ``busy_refusals`` without spending a daily call unit."""
    day = msk_day(now)
    await session.execute(
        pg_insert(McpUsageDay)
        .values(
            subscriber=subscriber,
            day=day,
            busy_refusals=1,
            updated_at=now,
        )
        .on_conflict_do_update(
            index_elements=[McpUsageDay.subscriber, McpUsageDay.day],
            set_={
                "busy_refusals": McpUsageDay.busy_refusals + 1,
                "updated_at": now,
            },
        )
    )


async def today_usage(
    session: AsyncSession, *, subscriber: str, now: datetime
) -> UsageSummary:
    """Today's call counts for ``subscriber`` (zeros when no row exists)."""
    day = msk_day(now)
    row = (
        await session.execute(
            select(
                McpUsageDay.vector_calls,
                McpUsageDay.transcript_calls,
                McpUsageDay.read_calls,
            ).where(
                and_(
                    McpUsageDay.subscriber == subscriber,
                    McpUsageDay.day == day,
                )
            )
        )
    ).one_or_none()
    if row is None:
        return UsageSummary(
            day=day, vector_calls=0, transcript_calls=0, read_calls=0
        )
    return UsageSummary(
        day=day,
        vector_calls=row.vector_calls,
        transcript_calls=row.transcript_calls,
        read_calls=row.read_calls,
    )
