"""Which alerted posts and videos are due an answer with their top
comments, and the record that one was sent.

The bot asks this on every poll (``bot/app.py``): a post or video whose
first comments reading stored something, about which an alert was
delivered with its message kept, and none of whose alerts has been
answered yet. Driven by the alerts — a table of a few thousand rows —
and landing on the schedule row by primary key: never a scan of the
comments themselves.

The answer is written on the alert that is answered, ``comments_sent_at``.
A post or video with any of its alerts carrying it is answered, so a
later alert about it — a digest's, or a band crossed late — sends no
second message.

Timing and delivery only, like ``db/tg_poll.py`` and ``db/tg_comments.py``
beside which it sits: nothing here reads a comment. What the message
says is read by the bot, from what the loaders of ``db/tg_comments.py`` and
``db/yt_comments.py`` return.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import Select, Subquery, exists, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from itgraph.db.models import (
    Alert,
    AlertDelivery,
    CommentThread,
    YtAlert,
    YtAlertDelivery,
    YtAlertRoute,
    YtCommentRead,
)

__all__ = [
    "DuePost",
    "DueVideo",
    "due_posts",
    "due_videos",
    "mark_post_answered",
    "mark_video_answered",
]


@dataclass(frozen=True, slots=True)
class DuePost:
    """One post due an answer with its top comments: the post, and the
    alert that is answered — the newest of those sent on its own, else the
    newest carried by a digest — with the message that carried it."""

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


def _oldest_first(chosen: Subquery, limit: int) -> Select[Any]:
    """The chosen rows, the reading that has waited longest first."""
    return (
        select(chosen)
        .order_by(chosen.c.read_at, chosen.c.alert_id)
        .limit(limit)
    )


async def due_posts(session: AsyncSession, *, limit: int) -> Sequence[DuePost]:
    """Telegram's: one row per post due an answer.

    An alert is one to answer when it was sent and the message that
    carried it is kept — the one test that leaves out a fold, an alert
    never sent, one excluded by its language and one sent before messages
    were kept, none of which has an id. ``DISTINCT ON`` the post, with the
    alert of its own first and the newest of those, picks the one to
    answer; a ``NOT EXISTS`` over the post's alerts applies the once. The
    first reading only: the second sends nothing.
    """
    told = aliased(Alert)
    chosen = (
        select(
            Alert.id.label("alert_id"),
            Alert.message_id.label("message_id"),
            Alert.channel_id.label("channel_id"),
            Alert.msg_id.label("msg_id"),
            CommentThread.first_read_at.label("read_at"),
        )
        .join(
            CommentThread,
            (CommentThread.channel_id == Alert.channel_id)
            & (CommentThread.msg_id == Alert.msg_id),
        )
        .where(
            Alert.message_id.is_not(None),
            func.coalesce(CommentThread.first_stored, 0) > 0,
            ~exists(
                select(told.id).where(
                    told.channel_id == Alert.channel_id,
                    told.msg_id == Alert.msg_id,
                    told.comments_sent_at.is_not(None),
                )
            ),
        )
        .distinct(Alert.channel_id, Alert.msg_id)
        .order_by(
            Alert.channel_id,
            Alert.msg_id,
            (Alert.delivery == AlertDelivery.DIRECT).desc(),
            Alert.delivered_at.desc(),
            Alert.id.desc(),
        )
        .subquery()
    )
    rows = await session.execute(_oldest_first(chosen, limit))
    return [DuePost(*row) for row in rows]


async def due_videos(
    session: AsyncSession, *, route: YtAlertRoute, limit: int
) -> Sequence[DueVideo]:
    """YouTube's, for one topic: the alerts that went to its route, as
    delivery recorded it — not as the channel is labelled now. Due on a
    post's terms; and answered once, whichever topic carried its alert."""
    told = aliased(YtAlert)
    chosen = (
        select(
            YtAlert.id.label("alert_id"),
            YtAlert.message_id.label("message_id"),
            YtAlert.video_id.label("video_id"),
            YtCommentRead.first_read_at.label("read_at"),
        )
        .join(YtCommentRead, YtCommentRead.video_id == YtAlert.video_id)
        .where(
            YtAlert.route == route,
            YtAlert.message_id.is_not(None),
            func.coalesce(YtCommentRead.first_stored, 0) > 0,
            ~exists(
                select(told.id).where(
                    told.video_id == YtAlert.video_id,
                    told.comments_sent_at.is_not(None),
                )
            ),
        )
        .distinct(YtAlert.video_id)
        .order_by(
            YtAlert.video_id,
            (YtAlert.delivery == YtAlertDelivery.DIRECT).desc(),
            YtAlert.delivered_at.desc(),
            YtAlert.id.desc(),
        )
        .subquery()
    )
    rows = await session.execute(_oldest_first(chosen, limit))
    return [DueVideo(*row) for row in rows]


async def mark_post_answered(
    session: AsyncSession, alert_id: int, *, at: datetime
) -> None:
    """Write the moment on the alert of a post that was answered."""
    await session.execute(
        update(Alert).where(Alert.id == alert_id).values(comments_sent_at=at)
    )


async def mark_video_answered(
    session: AsyncSession, alert_id: int, *, at: datetime
) -> None:
    """Write the moment on the alert of a video that was answered."""
    await session.execute(
        update(YtAlert)
        .where(YtAlert.id == alert_id)
        .values(comments_sent_at=at)
    )
