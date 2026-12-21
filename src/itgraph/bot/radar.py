"""The radar's messages to subscribers, subscription lifecycle, and expiry.

Subscription membership, terms, and notification markers live in
``bot_subscribers``: both ``itgraph-bot`` and ``yt-radar`` share one
source of truth. ``subscriber_key`` is re-exported from
``db.bot_subscriptions``.
"""

import logging
from datetime import datetime

from itgraph.bot.app import Blocked, BotStats, Edit, Sender
from itgraph.bot.copy import (
    BTN_SIMILAR,
    SUBSCRIPTION_EXPIRED,
    SUBSCRIPTION_LAST_DAY,
)
from itgraph.bot.destinations import Destination, subscriber_destination
from itgraph.bot.queues import YoutubeQueue
from itgraph.bot.tg_review import Keyboard
from itgraph.bot.top_comments import button
from itgraph.config import settings
from itgraph.db.bot_subscriptions import (
    close_inactive_radar_copies,
    due_expiry_notices,
    due_last_day_notices,
    mark_expired_notified,
    mark_last_day_notified,
    radar_subscribers,
    subscriber_key,
)
from itgraph.db.models import Platform, YtAlert
from itgraph.db.session import Database
from itgraph.db.yt_alerts import pending
from itgraph.db.yt_radar import (
    button_copies,
    claim_copies,
    mark_button,
    mark_copy_failed,
    mark_copy_sent,
    stop_subscriber,
)

__all__ = [
    "RADAR_HEADING",
    "deliver_radar",
    "process_subscription_lifecycle",
    "subscriber_key",
]

logger = logging.getLogger(__name__)

# What a radar message says before the alert it carries. The alert is the
# topic chat's own, so the heading is the only thing the radar adds.
RADAR_HEADING = (
    "🔥 <b>Горячая тема на Западе, о которой ещё молчит RU IT-Telegram</b>"
)

# As many copies a pass as alerts: a burst arrives over several passes.
BATCH = 10


def similar_button(video_id: str) -> Keyboard:
    """The one-tap similar-search button carried on a radar alert."""
    return (((BTN_SIMILAR, f"sm:{video_id}"),),)


def _radar_keyboard(video_id: str, alert_id: int) -> Keyboard:
    """``🔎 Похожее`` and ``👄 Топ комментариев`` on one row."""
    comments_row = button(Platform.YOUTUBE, alert_id)[0]
    return (((BTN_SIMILAR, f"sm:{video_id}"), *comments_row),)


async def process_subscription_lifecycle(
    database: Database,
    sender: Sender,
    stats: BotStats,
    *,
    now: datetime,
) -> None:
    """Close inactive radar copies and send last-day / expiry notices.

    Closing undelivered copies runs immediately even during quiet hours
    so revoked or expired subscriptions never leave stuck-alert alarms.
    Notification DMs wait for the radar's quiet window to end, fire at
    most once per term, and tolerate a user who blocked the bot.
    """
    async with database.session() as session:
        closed = await close_inactive_radar_copies(session, at=now)
    if closed:
        stats.expired_closed += closed
        logger.info(
            "closed %d undelivered radar copy(ies) for inactive subscribers",
            closed,
        )

    zone = settings.youtube_radar_timezone
    if subscriber_destination(settings, key="lifecycle", chat_id=0).is_quiet(
        now
    ):
        return

    async with database.session() as session:
        last_day = await due_last_day_notices(session, now=now, zone=zone)
    for sub in last_day:
        dest = subscriber_destination(
            settings, key=sub.subscriber, chat_id=sub.chat_id
        )
        blocked = False
        try:
            await sender.send(SUBSCRIPTION_LAST_DAY, destination=dest)
        except Blocked:
            blocked = True
            stats.stopped += 1
            logger.info(
                "subscriber %s blocked the bot during last-day notice",
                sub.subscriber,
            )
        except Exception:
            stats.failed += 1
            logger.warning(
                "could not send last-day notice to %s",
                sub.subscriber,
                exc_info=True,
            )
            continue
        async with database.session() as session:
            await mark_last_day_notified(
                session, subscriber=sub.subscriber, at=now, blocked=blocked
            )
        if not blocked:
            stats.last_day_notices += 1

    async with database.session() as session:
        expired = await due_expiry_notices(session, now=now)
    for sub in expired:
        dest = subscriber_destination(
            settings, key=sub.subscriber, chat_id=sub.chat_id
        )
        blocked = False
        try:
            await sender.send(
                SUBSCRIPTION_EXPIRED, destination=dest, preview=False
            )
        except Blocked:
            blocked = True
            stats.stopped += 1
            logger.info(
                "subscriber %s blocked the bot during expiry notice",
                sub.subscriber,
            )
        except Exception:
            stats.failed += 1
            logger.warning(
                "could not send expiry notice to %s",
                sub.subscriber,
                exc_info=True,
            )
            continue
        async with database.session() as session:
            await mark_expired_notified(
                session, subscriber=sub.subscriber, at=now, blocked=blocked
            )
        if not blocked:
            stats.expiry_notices += 1


async def deliver_radar(
    database: Database,
    sender: Sender,
    stats: BotStats,
    *,
    now: datetime,
) -> None:
    """Process lifecycle, send outstanding copies, and update buttons.

    Reads active, started, unblocked subscribers straight from Postgres.
    Inside quiet hours no radar messages go out; copies wait and go out
    when quiet hours end, one message each. A block stops the
    subscription and closes its copies.
    """
    await process_subscription_lifecycle(database, sender, stats, now=now)

    async with database.session() as session:
        active = await radar_subscribers(session, now=now)
    if not active:
        return
    destinations = {
        sub.subscriber: subscriber_destination(
            settings, key=sub.subscriber, chat_id=sub.chat_id
        )
        for sub in active
    }
    if next(iter(destinations.values())).is_quiet(now):
        return

    async with database.session() as session:
        copies = await claim_copies(
            session, subscribers=list(destinations), limit=BATCH, now=now
        )

    queue = YoutubeQueue()
    for copy in copies:
        destination = destinations[copy.subscriber]
        async with database.session() as session:
            alert = await session.get(YtAlert, copy.alert_id)
        if alert is None:
            continue
        text = await queue.render(
            database,
            pending(alert),
            destination,
            now=now,
            heading=RADAR_HEADING,
            russian=True,
        )
        if text is None:
            async with database.session() as session:
                await mark_copy_failed(
                    session,
                    video_id=copy.video_id,
                    subscriber=copy.subscriber,
                    error="nothing of the video is stored to render",
                )
            stats.failed += 1
            continue
        try:
            message_id = await sender.send(
                text,
                destination=destination,
                keyboard=similar_button(copy.video_id),
            )
        except Blocked:
            async with database.session() as session:
                closed = await stop_subscriber(
                    session, subscriber=copy.subscriber, at=now
                )
            stats.stopped += 1
            logger.info(
                "subscriber %s blocked the bot; stopped, %d copies closed",
                copy.subscriber,
                closed,
            )
            continue
        except Exception as exc:
            async with database.session() as session:
                await mark_copy_failed(
                    session,
                    video_id=copy.video_id,
                    subscriber=copy.subscriber,
                    error=str(exc),
                )
            stats.failed += 1
            logger.warning(
                "could not send radar alert %s to %s",
                copy.video_id,
                copy.subscriber,
                exc_info=True,
            )
            continue
        async with database.session() as session:
            await mark_copy_sent(
                session,
                video_id=copy.video_id,
                subscriber=copy.subscriber,
                at=now,
                message_id=message_id,
            )
        stats.radar += 1

    await _put_radar_buttons(
        database, sender, stats, destinations=destinations, now=now
    )


async def _put_radar_buttons(
    database: Database,
    sender: Sender,
    stats: BotStats,
    *,
    destinations: dict[str, Destination],
    now: datetime,
) -> None:
    """Put the top-comments button under every radar message due one.

    An edit, not a message: it waits for no quiet hour. Marked on the copy
    once answered, so a restart edits nothing twice; a message gone is given
    up and marked too, so it is not asked for on every pass for ever.
    """
    async with database.session() as session:
        due = await button_copies(
            session, subscribers=list(destinations), limit=BATCH
        )
    for copy in due:
        destination = destinations[copy.subscriber]
        try:
            outcome = await sender.edit_keyboard(
                destination,
                copy.message_id,
                _radar_keyboard(copy.video_id, copy.alert_id),
            )
        except Exception:
            stats.failed += 1
            logger.warning(
                "could not put the top-comments button under radar alert %s",
                copy.video_id,
                exc_info=True,
            )
            continue
        if outcome is Edit.GONE:
            stats.given_up += 1
        else:
            stats.buttons += 1
        async with database.session() as session:
            await mark_button(
                session,
                video_id=copy.video_id,
                subscriber=copy.subscriber,
                at=now,
            )
