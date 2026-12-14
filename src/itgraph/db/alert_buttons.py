"""Which alerted posts and videos are due the top-comments button under
the message that carried their alert, and the record that it was put.

The bot asks this on every poll (``bot/app.py``): an alert sent on its
own, about a post or video whose newest reading stored a comment, whose
message is kept and which carries no mark yet. Driven by the alerts — a
table of a few thousand rows — and landing on the schedule row by primary
key: never a scan of the comments themselves.

The mark is written on the alert whose message got the button,
``comments_button_at``. Each alert sent on its own about a post gets a
button under its own message, so the mark is the alert's and not the
post's. An alert carried by a digest gets none: one message carries
several, and a row of buttons under it would not say which is whose.

Timing and delivery only, like ``db/tg_poll.py`` and ``db/tg_comments.py``
beside which it sits: nothing here reads a comment. What a press shows is
read by the bot, from what the loaders of ``db/tg_comments.py`` and
``db/yt_comments.py`` return.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import ColumnElement, Select, case, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import InstrumentedAttribute

from itgraph.db.models import (
    Alert,
    AlertDelivery,
    CommentThread,
    YtAlert,
    YtAlertDelivery,
    YtAlertRoute,
    YtCommentRead,
)
from itgraph.db.yt_comments import newest_video_reading

__all__ = [
    "DuePost",
    "DueVideo",
    "due_posts",
    "due_videos",
    "mark_post_button",
    "mark_video_button",
]


@dataclass(frozen=True, slots=True)
class DuePost:
    """One post due the top-comments button under the message that
    carried an alert about it: the alert, that message, and the reading
    that made it due."""

    alert_id: int
    message_id: int
    channel_id: int
    msg_id: int
    read_at: datetime


@dataclass(frozen=True, slots=True)
class DueVideo:
    """A video's, as ``DuePost`` is a post's."""

    alert_id: int
    message_id: int
    video_id: str
    read_at: datetime


def newest_reading(
    first_at: InstrumentedAttribute[datetime | None],
    first_stored: InstrumentedAttribute[int | None],
    second_at: InstrumentedAttribute[datetime | None],
    second_stored: InstrumentedAttribute[int | None],
) -> tuple[ColumnElement[int], ColumnElement[datetime | None]]:
    """How many comments the newest reading stored, and when it was
    taken: the second reading where there is one, else the first — as the
    loaders read a thread.

    The button promises what a press will show. A thread the second
    reading found empty has nothing to show, and one whose first reading
    stored nothing and whose second stored some has something.
    """
    again = second_at.is_not(None)
    return (
        case(
            (again, func.coalesce(second_stored, 0)),
            else_=func.coalesce(first_stored, 0),
        ),
        case((again, second_at), else_=first_at),
    )


async def due_posts(session: AsyncSession, *, limit: int) -> Sequence[DuePost]:
    """Telegram's: one row per alert due the button.

    Sent on its own, so never a fold or a digest's line; with the message
    that carried it kept, so never one sent before messages were recorded;
    unmarked, so never one already edited or given up. Every alert about
    the post is due on its own, and the reading that has waited longest
    comes first.
    """
    stored, read_at = newest_reading(
        CommentThread.first_read_at,
        CommentThread.first_stored,
        CommentThread.second_read_at,
        CommentThread.second_stored,
    )
    statement: Select[Any] = (
        select(
            Alert.id.label("alert_id"),
            Alert.message_id.label("message_id"),
            Alert.channel_id.label("channel_id"),
            Alert.msg_id.label("msg_id"),
            read_at.label("read_at"),
        )
        .join(
            CommentThread,
            (CommentThread.channel_id == Alert.channel_id)
            & (CommentThread.msg_id == Alert.msg_id),
        )
        .where(
            Alert.delivery == AlertDelivery.DIRECT,
            Alert.message_id.is_not(None),
            Alert.comments_button_at.is_(None),
            stored > 0,
        )
        .order_by(read_at, Alert.id)
        .limit(limit)
    )
    rows = await session.execute(statement)
    return [DuePost(*row) for row in rows]


async def due_videos(
    session: AsyncSession, *, route: YtAlertRoute, limit: int
) -> Sequence[DueVideo]:
    """YouTube's, for one topic: the alerts that went to its route, as
    delivery recorded it — not as the channel is labelled now. Due on a
    post's terms, using the newest reading across urgent, first, and
    second reads."""
    raw_stored, read_at = newest_video_reading(
        urgent_at=YtCommentRead.urgent_read_at,
        urgent_value=YtCommentRead.urgent_stored,
        first_at=YtCommentRead.first_read_at,
        first_value=YtCommentRead.first_stored,
        second_at=YtCommentRead.second_read_at,
        second_value=YtCommentRead.second_stored,
    )
    stored = func.coalesce(raw_stored, 0)
    statement: Select[Any] = (
        select(
            YtAlert.id.label("alert_id"),
            YtAlert.message_id.label("message_id"),
            YtAlert.video_id.label("video_id"),
            read_at.label("read_at"),
        )
        .join(YtCommentRead, YtCommentRead.video_id == YtAlert.video_id)
        .where(
            YtAlert.route == route,
            YtAlert.delivery == YtAlertDelivery.DIRECT,
            YtAlert.message_id.is_not(None),
            YtAlert.comments_button_at.is_(None),
            stored > 0,
        )
        .order_by(read_at, YtAlert.id)
        .limit(limit)
    )
    rows = await session.execute(statement)
    return [DueVideo(*row) for row in rows]


async def mark_post_button(
    session: AsyncSession, alert_id: int, *, at: datetime
) -> None:
    """Write the moment on the alert whose message got its button, or was
    given up for a message the chat no longer holds."""
    await session.execute(
        update(Alert).where(Alert.id == alert_id).values(comments_button_at=at)
    )


async def mark_video_button(
    session: AsyncSession, alert_id: int, *, at: datetime
) -> None:
    """A video's, as ``mark_post_button`` is a post's."""
    await session.execute(
        update(YtAlert)
        .where(YtAlert.id == alert_id)
        .values(comments_button_at=at)
    )
