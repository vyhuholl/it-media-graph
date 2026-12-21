"""The radar's messages to subscribers, and the state of each copy.

Not a queue of the topics: a destination there carries a digest, a daily
cap and a hold-until-the-summary, and a subscriber's chat has none of the
three. What it shares is the sender and the renderer, so a radar alert reads
as a YouTube alert with a heading over it.

The list of subscribers is the bot's alone, from settings; the database
holds a hash of each chat id, and this module is where the two meet: it
hashes the list it has, so a copy's key finds its chat and no id is ever
stored.
"""

import hashlib
import logging
from datetime import datetime

from itgraph.bot.app import Blocked, BotStats, Edit, Sender
from itgraph.bot.copy import BTN_SIMILAR
from itgraph.bot.destinations import Destination, subscriber_destination
from itgraph.bot.queues import YoutubeQueue
from itgraph.bot.tg_review import Keyboard
from itgraph.bot.top_comments import button
from itgraph.config import settings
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

__all__ = ["RADAR_HEADING", "deliver_radar", "subscriber_key"]

logger = logging.getLogger(__name__)

# What a radar message says before the alert it carries. The alert is the
# topic chat's own, so the heading is the only thing the radar adds.
RADAR_HEADING = (
    "🔥 <b>Горячая тема на Западе, о которой ещё молчит RU IT-Telegram</b>"
)

# As many copies a pass as alerts: a burst arrives over several passes.
BATCH = 10


def subscriber_key(chat_id: int) -> str:
    """A subscriber's key: blake2b of the chat id, sixteen bytes as hex.

    The same hash on both sides of the database: the bot makes it from its
    list to find a copy's chat, and nothing ever needs the other's id.
    """
    return hashlib.blake2b(str(chat_id).encode(), digest_size=16).hexdigest()


def similar_button(video_id: str) -> Keyboard:
    """The one-tap similar-search button carried on a radar alert."""
    return (((BTN_SIMILAR, f"sm:{video_id}"),),)


def _radar_keyboard(video_id: str, alert_id: int) -> Keyboard:
    """``🔎 Похожее`` and ``👄 Топ комментариев`` on one row."""
    comments_row = button(Platform.YOUTUBE, alert_id)[0]
    return (((BTN_SIMILAR, f"sm:{video_id}"), *comments_row),)


async def deliver_radar(
    database: Database,
    sender: Sender,
    stats: BotStats,
    *,
    now: datetime,
) -> None:
    """Send outstanding copies and put their buttons, once a pass.

    With no subscriber listed nothing is asked of the database. Inside the
    quiet hours nothing is sent, and what waited goes out when they end,
    one message each. A refusal that says the subscriber blocked the bot
    stops the subscription and closes their copies; any other counts an
    attempt and leaves the copy for a later pass.
    """
    chats = {
        subscriber_key(chat_id): chat_id
        for chat_id in settings.bot_subscriber_ids
    }
    if not chats:
        return
    destinations = {
        key: subscriber_destination(settings, key=key, chat_id=chat)
        for key, chat in chats.items()
    }
    if next(iter(destinations.values())).is_quiet(now):
        return

    async with database.session() as session:
        copies = await claim_copies(
            session, subscribers=list(destinations), limit=BATCH
        )

    queue = YoutubeQueue()
    for copy in copies:
        destination = destinations[copy.subscriber]
        async with database.session() as session:
            alert = await session.get(YtAlert, copy.alert_id)
        if alert is None:
            continue
        # The summary in Russian where one is stored: the radar writes to
        # readers who write in Russian, and its destination is a chat's
        # and no topic's, so it says so where a topic is told by its route.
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
