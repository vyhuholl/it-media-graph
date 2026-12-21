"""The alert bot: reads the queues, sends to the configured chats.

The only process here that talks to Telegram over the Bot API rather than
MTProto, and the difference is the point. It holds no Telethon session,
takes no session lease, and therefore runs while collection runs. It also
carries a token that may end up on a machine the operator does not own,
which is why its database role can write nothing but the delivery state
of the two alert queues.

**The poll is the correctness mechanism.** Every alert is delivered
because the poll comes round, whatever happened while the bot was down.

The delivery ordering is claim → commit → send → mark, and it is spelled
out in ``db/tg_alerts.py``. The residual failure is a duplicate message, not
a lost one, which is the right way round for something whose whole job is
to tell you when something happened.

Two queues — Telegram's posts, YouTube's videos — and a destination per
topic of the one chat, each keeping its own account. Everything here is
the same for all of them; what differs is in ``bot/queues.py``.

**And each destination's day summary** (`bot/summary.py`): as its quiet
window begins, one recap of every alert it was sent directly in the day
that has just ended — silent on a day nothing was, counted nowhere, and
recorded in the database so a restart does not repeat it.

**And the top-comments button under an alert** (`alert-comment-followups`):
once a reading of an alerted post's or video's comments has stored some,
the button goes under the message that carried the alert — put there by an
edit, which sends nothing, and never under a digest's part. Not an alert,
so neither capped nor digested nor in the day summary, and put whatever
the hour; a press on it sends the top comments as a reply, writes nothing,
and leaves the button where it is. Each marked on its alert as it goes,
so no message is edited twice.

**And a summary written into an alert** (`youtube-alerts`): a video's
summary is almost never stored by the time an alert about it is sent.
Where one is stored afterwards, it goes into the message of an alert sent
on its own — the message edited to read as it would have read with the
summary, which sends nothing and waits for no quiet hour — and never into
a digest's part, nor twice into one message. Marked on the alert as it
goes.

**And the weekly lists** of both platforms — one per YouTube topic and
week, and Telegram's one a week to the chat's Telegram topic: not
alerts, so neither capped nor held for the digest, but sent only
outside quiet hours, in parts, each part marked as it goes — so a
failed part is sent again and the parts before it are not. That loop is
one; what differs per platform — which lists a destination takes, how a
header and an entry read, how a list is marked — is its
``WeeklySource``.

**A list's second wind** (`add-second-wind`) follows its entries in the
same parts, and only for a list computed while its platform's section was
switched on: entries and second wind entries are one run of items, each
part marking what it carried, so a resumed list sends neither twice.

**And Telegram's rising offers** (`tg-rising-review`): a card per offer
to the chat's Telegram topic, in rank order, with the buttons that review
it — outside quiet hours, neither capped nor digested, each marked as it
goes. An offer whose channel was reviewed some other way first is closed
unsent.

**And YouTube's** (`yt-rising-review`): the same cards into the one
chat's YouTube topics, each to the topic of its language — read from
its payload's `defaultLanguage` when that is one of the two, else the
English topic — each topic claiming its own, so a topic that refuses
fails the send and nothing of the offer goes anywhere else.

**And the possible families of both platforms** (`affiliation-offers`),
raised by the unattended detection: a card per pair with «Да» and «Нет»,
to Telegram's topic for a Telegram pair and to the Russian topic for a
YouTube pair with a `ru` seed on a side, else the English one — outside
quiet hours, with no ceiling on a day, neither capped nor digested,
strongest first, each marked as it goes with the message that carried
it. A pair decided some other way, or made one family, before its card
went is closed unsent; one with no seed on a side any more is left for
later. A candidate of a pair confirmed in the bot gets a card of its
own under the pair's — sent at the press whatever the hour, and again
by a later pass where that send failed — with the rising review's
buttons. And each pass ends with the sweep: a sent card that lost its
question is drawn again, says so in a line under it, and loses its
buttons by one edit, whatever the hour.
"""

import asyncio
import enum
import logging
from abc import ABC, abstractmethod
from collections.abc import Awaitable, Callable, Sequence
from contextlib import suppress
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol

from sqlalchemy.ext.asyncio import AsyncSession

from itgraph.bot import family
from itgraph.bot.destinations import (
    Destination,
    Platform,
    telegram_destination,
    youtube_destinations,
)
from itgraph.bot.queues import Queue, TelegramQueue, YoutubeQueue
from itgraph.bot.render import (
    SECOND_WIND_NONE,
    TgRevivalView,
    TgWeeklyEntryView,
    WeeklyEntryView,
    YtRevivalView,
    digest_parts,
    message_parts,
    render_tg_revival,
    render_tg_weekly_entry,
    render_weekly_entry,
    render_yt_revival,
    tg_weekly_empty,
    tg_weekly_gone,
    tg_weekly_header,
    weekly_empty,
    weekly_gone,
    weekly_header,
)
from itgraph.bot.summary import maybe_summary
from itgraph.bot.tg_review import (
    CardView,
    Keyboard,
    channel_link,
    first_step,
    render_card,
)
from itgraph.bot.top_comments import button
from itgraph.bot.yt_review import (
    ChannelView,
    LinkCardView,
    read_channel,
    render_link_card,
)
from itgraph.bot.yt_review import (
    channel_link as yt_channel_link,
)
from itgraph.bot.yt_review import (
    first_step as yt_first_step,
)
from itgraph.config import settings
from itgraph.db import affiliation_offers as cross_families
from itgraph.db import tg_affiliation_offers as tg_families
from itgraph.db import tg_weekly
from itgraph.db import yt_affiliation_offers as yt_families
from itgraph.db.models import (
    AffiliationDecision,
    ChannelStatus,
    YtAlertRoute,
    YtVideoFormat,
)
from itgraph.db.session import Database
from itgraph.db.tg_alerts import alert_evidence, digest_is_due
from itgraph.db.tg_offers import (
    PendingOffer,
    card_posts,
    claim_offers,
    mark_offer_delivered,
    mark_offer_failed,
)
from itgraph.db.yt_offers import (
    PendingOffer as YtPendingOffer,
)
from itgraph.db.yt_offers import (
    claim_offers as claim_yt_offers,
)
from itgraph.db.yt_offers import (
    mark_offer_delivered as mark_yt_offer_delivered,
)
from itgraph.db.yt_offers import (
    mark_offer_failed as mark_yt_offer_failed,
)
from itgraph.db.yt_weekly import (
    PendingList,
    claim_lists,
    entry_evidence,
    mark_entries_delivered,
    mark_list_delivered,
    mark_list_failed,
    mark_revivals_delivered,
    revival_evidence,
)
from itgraph.scoring.weeks import WEEK

__all__ = [
    "Blocked",
    "BotStats",
    "Edit",
    "Sender",
    "TelegramLists",
    "TooFast",
    "WeeklySource",
    "YoutubeLists",
    "configured_queues",
    "deliver_once",
    "run_bot",
    "send_family_review",
    "supervise",
]

logger = logging.getLogger(__name__)

# How many alerts one pass will claim for one destination. Bounded so a
# burst is delivered in several passes rather than as one wall of
# messages the reader scrolls past.
BATCH = 10

type Queues = Sequence[tuple[Queue[Any, Any], Sequence[Destination]]]


class Blocked(Exception):
    """Telegram refused because the chat's owner blocked the bot.

    Its own exception so the delivery loop can tell a block from any other
    refusal without knowing aiogram: a block stops the subscription, and
    anything else is an attempt.
    """


class TooFast(Exception):
    """Telegram asked the sender to wait before trying that chat again.

    Raised from aiogram's ``RetryAfter`` inside ``BotSender`` so the
    applications worker can wait ``retry_after`` seconds without importing
    aiogram, while the delivery loop treats it as the failed attempt it
    always was.
    """

    def __init__(self, retry_after: float, message: str = "") -> None:
        self.retry_after = float(retry_after)
        super().__init__(message or f"retry after {self.retry_after}s")


class Edit(enum.StrEnum):
    """What Telegram said of an edit of a message already sent: its
    keyboard, or its text."""

    PUT = "put"
    # The message was already as asked: the keyboard the one asked for, or
    # the text the one there — two bots on one message, or a bot that died
    # between an edit and its mark.
    ALREADY = "already"
    # The chat no longer holds the message, or will not let it be edited:
    # deleted by hand, most likely.
    GONE = "gone"


class Sender:
    """What the delivery loop needs from Telegram, and nothing more.

    A seam rather than a wrapper for its own sake: everything below is
    testable without aiogram, a network, or a token, and the one place
    that touches the Bot API is small enough to read in full.
    """

    async def send(
        self,
        text: str,
        *,
        destination: Destination,
        preview: bool = True,
        preview_url: str | None = None,
        keyboard: Keyboard | None = None,
        reply_to: int | None = None,
    ) -> int:
        """Send ``text`` to the destination, and return the id of the
        message sent: what an alert's row keeps, to edit its message by.
        ``preview=False`` shows no link preview, for a message of many
        links. ``preview_url`` names the link to preview, and ``keyboard``
        the buttons under the message — a rising offer's card alone has
        either. ``reply_to`` sends it as a reply to a message of the same
        topic, which keeps it in that topic."""
        raise NotImplementedError

    async def edit_keyboard(
        self, destination: Destination, message_id: int, keyboard: Keyboard
    ) -> Edit:
        """Put ``keyboard`` under a message already sent — changing
        nothing else on it, and sending nothing — and return what Telegram
        said of it."""
        raise NotImplementedError

    async def edit_text(
        self, destination: Destination, message_id: int, text: str
    ) -> Edit:
        """Rewrite the text of a message already sent — leaving its
        keyboard and its link preview as they are, and sending nothing —
        and return what Telegram said of it."""
        raise NotImplementedError

    async def close_card(
        self, destination: Destination, message_id: int, text: str
    ) -> Edit:
        """Rewrite the text of a card already sent and take its buttons
        off — sending nothing — and return what Telegram said of it."""
        raise NotImplementedError


@dataclass(slots=True)
class BotStats:
    """What the bot has done since it started."""

    sent: int = 0
    digested: int = 0
    excluded: int = 0
    failed: int = 0
    lists: int = 0
    offers: int = 0
    # Possible families offered: a pair's card or a candidate's.
    families: int = 0
    # Sent family cards retired: their question gone, their buttons with it.
    closed: int = 0
    summaries: int = 0
    buttons: int = 0
    # Summaries written into the messages of alerts sent without them.
    summaries_in: int = 0
    # Radar alerts sent to subscribers, and subscriptions stopped because
    # one blocked the bot.
    radar: int = 0
    stopped: int = 0
    # Alerts whose top-comments button could not be put, or whose summary
    # could not be written in: the chat no longer holds their message.
    given_up: int = 0
    # Public search and early-access application counters (`bot-search`).
    searched: int = 0
    spent: int = 0
    refused: int = 0
    failed_searches: int = 0
    similar: int = 0
    applications: int = 0
    applications_dropped: int = 0
    # When each destination's digest last went out, by its key. In memory:
    # a bot that restarts sends its next digest at the next hour, not at
    # once, so restarting is not a way to make it repeat itself.
    last_digest_at: dict[str, datetime] = field(default_factory=dict)

    def line(self) -> str:
        line = f"sent {self.sent}, digested {self.digested}"
        if self.excluded:
            line += f", {self.excluded} excluded"
        if self.lists:
            line += f", {self.lists} weekly list(s)"
        if self.offers:
            line += f", {self.offers} rising offer(s)"
        if self.families:
            line += f", {self.families} family card(s)"
        if self.closed:
            line += f", {self.closed} family card(s) closed"
        if self.summaries:
            line += f", {self.summaries} day summary(s)"
        if self.buttons:
            line += f", {self.buttons} top-comments button(s)"
        if self.summaries_in:
            line += f", {self.summaries_in} summar(ies) written in"
        if self.radar:
            line += f", {self.radar} radar alert(s)"
        if self.stopped:
            line += f", {self.stopped} subscription(s) stopped"
        if self.given_up:
            line += f", {self.given_up} given up"
        if self.searched:
            line += f", {self.searched} searched"
        if self.spent:
            line += f", {self.spent} spent"
        if self.refused:
            line += f", {self.refused} refused"
        if self.failed_searches:
            line += f", {self.failed_searches} failed_searches"
        if self.similar:
            line += f", {self.similar} similar"
        if self.applications:
            line += f", {self.applications} applications"
        if self.applications_dropped:
            line += f", {self.applications_dropped} applications_dropped"
        if self.failed:
            line += f", {self.failed} failed"
        return line


def configured_queues() -> Queues:
    """Each queue with the destinations the settings give it.

    YouTube's only where its chat is configured: without it no YouTube
    alert is sent, and one raised waits, counted as undelivered.
    """
    queues: list[tuple[Queue[Any, Any], Sequence[Destination]]] = []
    telegram = telegram_destination(settings)
    if telegram is not None:
        queues.append((TelegramQueue(), [telegram]))
    youtube = youtube_destinations(settings)
    if youtube:
        queues.append((YoutubeQueue(), list(youtube.values())))
    return queues


async def deliver_once(
    database: Database,
    sender: Sender,
    stats: BotStats,
    *,
    now: datetime | None = None,
    queues: Queues | None = None,
) -> None:
    """One pass over every queue: send what is due, hold what is not.

    Per queue: first close what no destination takes, then for each
    destination send what may go directly and the digest if it is due,
    then settle every fold whose head has gone out — on every pass and
    whatever the pass did, so a fold recorded after its head was sent is
    settled by the same statement as one that was counted in it.
    """
    moment = now or datetime.now(UTC)
    for queue, destinations in (
        configured_queues() if queues is None else queues
    ):
        async with database.session() as session:
            excluded = await queue.exclude(session, at=moment)
        if excluded:
            logger.info(
                "%d %s alert(s) excluded: no topic for their language",
                excluded,
                queue.platform.value,
            )
            stats.excluded += excluded
        for destination in destinations:
            await _deliver_due(
                database, queue, destination, sender, stats, now=moment
            )
            await _maybe_digest(
                database, queue, destination, sender, stats, now=moment
            )
            # After the direct sends of this pass, so that an alert sent
            # while its top comments were already stored gets its button
            # in the pass that sent it.
            await _put_top_comments_buttons(
                database, queue, destination, sender, stats
            )
            await _write_summaries_in(
                database, queue, destination, sender, stats
            )
            await maybe_summary(
                database, queue, destination, sender, stats, now=moment
            )
            await _deliver_weekly(
                database,
                WEEKLY[queue.platform],
                destination,
                sender,
                stats,
                now=moment,
            )
            await _deliver_offers(
                database, destination, sender, stats, now=moment
            )
            await _deliver_yt_offers(
                database, destination, sender, stats, now=moment
            )
            await _deliver_family_cards(
                database, destination, sender, stats, now=moment
            )
            await _close_family_cards(database, destination, sender, stats)
        async with database.session() as session:
            await queue.settle(session, at=datetime.now(UTC))
    # The radar's own copies, once a pass: they are not a queue of the topics
    # and keep no digest or cap.
    from itgraph.bot.radar import deliver_radar

    await deliver_radar(database, sender, stats, now=moment)


async def _deliver_due(
    database: Database,
    queue: Queue[Any, Any],
    destination: Destination,
    sender: Sender,
    stats: BotStats,
    *,
    now: datetime,
) -> None:
    """Send what is due here and set aside what belongs to the digest.

    Two reasons an alert is held rather than sent, and neither is a drop.
    Raised in quiet hours, it belongs to the digest even once the bot may
    speak: otherwise the end of quiet hours would fire the whole night at
    once, which is the burst the window exists to prevent, and a six-hour
    old alert is a record rather than news. Past the day's cap, enough
    has been said today. Either way it is marked held, so the next pass
    claims what was raised after it rather than claiming it again — ten
    of them at the head of the queue used to stop every direct send until
    the digest.
    """
    async with database.session() as session:
        claimed = await queue.claim(
            session, destination, held=False, limit=BATCH
        )
    if not claimed:
        return

    hold = [
        alert.id for alert in claimed if destination.is_quiet(alert.raised_at)
    ]

    # While the window holds, nothing is sent. What was raised before it
    # and not yet sent waits for it to end and goes directly then.
    if not destination.is_quiet(now):
        async with database.session() as session:
            sent_today = await queue.sent_directly_since(
                session, destination, since=now - timedelta(days=1)
            )
        for alert in claimed:
            if alert.id in hold:
                continue
            if sent_today >= destination.daily_cap:
                hold.append(alert.id)
                continue
            text = await queue.render(database, alert, destination, now=now)
            if text is None:
                logger.warning(
                    "%s alert %d refers to something that is gone; skipping",
                    queue.platform.value,
                    alert.id,
                )
                continue
            try:
                message_id = await sender.send(text, destination=destination)
            except Exception as exc:
                # Deliberately everything. A send failing for any reason
                # must leave the alert outstanding rather than take the
                # loop down; the alternative is a bot that dies on one
                # malformed message and stops reporting anything at all.
                logger.warning(
                    "could not deliver %s alert %d to %s",
                    queue.platform.value,
                    alert.id,
                    destination.key,
                    exc_info=True,
                )
                async with database.session() as session:
                    await queue.failed(
                        session,
                        [alert.id],
                        error=f"{type(exc).__name__}: {exc}",
                    )
                stats.failed += 1
                continue

            async with database.session() as session:
                await queue.delivered(
                    session,
                    [alert.id],
                    destination,
                    delivery="direct",
                    at=datetime.now(UTC),
                    message_id=message_id,
                )
            stats.sent += 1
            sent_today += 1

    if hold:
        logger.debug(
            "%d alert(s) held for %s's digest", len(hold), destination.key
        )
        async with database.session() as session:
            await queue.hold(session, hold, at=now)


async def _maybe_digest(
    database: Database,
    queue: Queue[Any, Any],
    destination: Destination,
    sender: Sender,
    stats: BotStats,
    *,
    now: datetime,
) -> None:
    """Send a destination's summary, if one is due and it holds anything.

    A digest covering nothing is not sent: a daily message saying nothing
    happened trains the reader to ignore the channel, which is the one
    outcome that makes every other guarantee here worthless.

    Every held alert goes, in as many parts as fit. A part that fails
    counts a failed attempt on each of its alerts and is sent again on the
    next pass; the parts already sent are marked and are not. The digest
    counts as sent only once every part has gone.
    """
    if not digest_is_due(
        now,
        hour=destination.digest_hour,
        last=stats.last_digest_at.get(destination.key),
        zone=destination.zone,
    ):
        return

    async with database.session() as session:
        held = await queue.claim(session, destination, held=True, limit=None)

    if not held:
        stats.last_digest_at[destination.key] = now
        return

    entries: list[tuple[int, str]] = []
    gone: list[int] = []
    for alert in held:
        text = await queue.render(database, alert, destination, now=now)
        if text is None:
            gone.append(alert.id)
        else:
            entries.append((alert.id, text))

    parts = digest_parts([text for _, text in entries], held=len(held))
    complete = True
    for number, part in enumerate(parts):
        ids = [entries[index][0] for index in part.entries]
        # What vanished is counted in the header and goes with the first
        # part, so it is settled once the reader has been told the count.
        if number == 0:
            ids += gone
        try:
            message_id = await sender.send(part.text, destination=destination)
        except Exception as exc:
            logger.warning(
                "could not deliver part %d of %d of %s's digest",
                number + 1,
                len(parts),
                destination.key,
                exc_info=True,
            )
            async with database.session() as session:
                await queue.failed(
                    session, ids, error=f"{type(exc).__name__}: {exc}"
                )
            stats.failed += len(ids)
            complete = False
            continue
        async with database.session() as session:
            await queue.delivered(
                session,
                ids,
                destination,
                delivery="digest",
                at=datetime.now(UTC),
                message_id=message_id,
            )
        stats.digested += len(ids)

    if complete:
        stats.last_digest_at[destination.key] = now


async def _put_top_comments_buttons(
    database: Database,
    queue: Queue[Any, Any],
    destination: Destination,
    sender: Sender,
    stats: BotStats,
) -> None:
    """Put the top-comments button under the message of every alert of
    this destination that is due one.

    An edit, and not a message: nothing arrives in the chat, so this
    waits for no quiet hour and is counted nowhere but the bot's own
    line. At most ``BATCH`` a pass, the reading that has waited longest
    first. Each is marked on its alert once the edit is answered, so a
    restart edits nothing twice.

    An edit that fails is logged and counted, and the pass goes on to the
    next: one alert's failure must not hold another's, and it stays due
    for the next pass. A message the chat no longer holds — deleted by
    hand — is given up: marked as well, so that it is not asked for on
    every pass for ever.
    """
    async with database.session() as session:
        due = await queue.buttons(session, destination, limit=BATCH)
    for alert in due:
        try:
            outcome = await sender.edit_keyboard(
                destination,
                alert.message_id,
                button(queue.platform, alert.alert_id),
            )
        except Exception:
            # Everything, as for an alert: an edit that cannot be made
            # waits, and the bot goes on.
            logger.warning(
                "could not put the top-comments button under %s alert %d",
                queue.platform.value,
                alert.alert_id,
                exc_info=True,
            )
            stats.failed += 1
            continue
        if outcome is Edit.GONE:
            logger.info(
                "the message of %s alert %d is gone; its top-comments "
                "button is given up",
                queue.platform.value,
                alert.alert_id,
            )
            stats.given_up += 1
        else:
            stats.buttons += 1
        async with database.session() as session:
            await queue.buttoned(session, alert, at=datetime.now(UTC))


async def _write_summaries_in(
    database: Database,
    queue: Queue[Any, Any],
    destination: Destination,
    sender: Sender,
    stats: BotStats,
) -> None:
    """Write a stored summary into the message of every alert of this
    destination that went without one.

    A summary is almost never stored by the time an alert is sent. The
    message is drawn again as the alert was sent, at the moment of its
    delivery, with the summary its video has since gained — so only the
    summary's lines differ — and the edit asks for the text alone: nothing
    is sent, the button under the message and its link preview stay, and
    this waits for no quiet hour and is counted nowhere but the bot's own
    line. At most ``BATCH`` a pass, the delivery that has waited longest
    first. Each is marked on its alert once the edit is answered, so no
    message is edited for a summary twice, whatever the bot does and
    however the video is summarized again.

    A failure as the top-comments button's, and for the same reasons: one
    alert's failure must not hold another's, so it stays due for the next
    pass; a message the chat no longer holds — deleted by hand — is given
    up and marked, so that it is not asked for on every pass for ever.
    """
    due = await queue.summaries(database, destination, limit=BATCH)
    for edit in due:
        if edit.text is None:
            logger.warning(
                "%s alert %d refers to something that is gone; its summary "
                "is not written in",
                queue.platform.value,
                edit.alert_id,
            )
            stats.failed += 1
            continue
        try:
            outcome = await sender.edit_text(
                destination, edit.message_id, edit.text
            )
        except Exception:
            # Everything, as for an alert: an edit that cannot be made
            # waits, and the bot goes on.
            logger.warning(
                "could not write a summary into the message of %s alert %d",
                queue.platform.value,
                edit.alert_id,
                exc_info=True,
            )
            stats.failed += 1
            continue
        if outcome is Edit.GONE:
            logger.info(
                "the message of %s alert %d is gone; its summary is given up",
                queue.platform.value,
                edit.alert_id,
            )
            stats.given_up += 1
        else:
            stats.summaries_in += 1
        async with database.session() as session:
            await queue.summary_written(
                session, edit.alert_id, at=datetime.now(UTC)
            )


class WeeklyPending(Protocol):
    """What delivery needs to know of a claimed list, whichever platform.

    ``sent`` is how many of its entries went in an earlier part, and
    ``entries`` those still to send.
    """

    @property
    def id(self) -> int: ...

    @property
    def sent(self) -> int: ...

    @property
    def entries(self) -> Sequence[object]: ...

    @property
    def second_wind_shown(self) -> bool: ...

    @property
    def revivals_sent(self) -> int: ...


class WeeklySource[L: WeeklyPending](ABC):
    """One platform's weekly lists, as delivery sees them."""

    @abstractmethod
    def takes(self, destination: Destination) -> bool:
        """Whether this destination receives this platform's lists."""

    @abstractmethod
    async def claim(
        self, session: AsyncSession, destination: Destination
    ) -> Sequence[L]:
        """The destination's undelivered lists, oldest week first."""

    @abstractmethod
    def header(
        self,
        pending: L,
        destination: Destination,
        *,
        continued: bool,
        now: datetime,
    ) -> str: ...

    @abstractmethod
    def empty(self, header: str) -> str:
        """A list with nothing on it."""

    @abstractmethod
    def gone(self, header: str) -> str:
        """A list whose every entry went before it could be sent."""

    @abstractmethod
    async def show(
        self,
        database: Database,
        pending: L,
        destination: Destination,
        *,
        now: datetime,
    ) -> list[tuple[int, str]]:
        """Each entry whose post or video is still there, as its rank and
        text, numbered on from the entries already sent."""

    @abstractmethod
    async def show_revivals(
        self,
        database: Database,
        pending: L,
        destination: Destination,
        *,
        now: datetime,
    ) -> list[tuple[int, str]]:
        """Each second wind entry whose post or video is still there, as
        its rank and text, numbered on from those already sent; the
        section's heading in the first, when none went before."""

    @abstractmethod
    async def entries_delivered(
        self,
        session: AsyncSession,
        list_id: int,
        ranks: Sequence[int],
        *,
        at: datetime,
    ) -> None: ...

    @abstractmethod
    async def revivals_delivered(
        self,
        session: AsyncSession,
        list_id: int,
        ranks: Sequence[int],
        *,
        at: datetime,
    ) -> None: ...

    @abstractmethod
    async def delivered(
        self, session: AsyncSession, list_id: int, *, at: datetime
    ) -> None: ...

    @abstractmethod
    async def failed(
        self, session: AsyncSession, list_id: int, *, error: str
    ) -> None: ...


class YoutubeLists(WeeklySource[PendingList]):
    """``yt_weekly_lists``: each language's list to its topic."""

    def takes(self, destination: Destination) -> bool:
        return destination.route is not None

    async def claim(
        self, session: AsyncSession, destination: Destination
    ) -> Sequence[PendingList]:
        if destination.route is None:  # pragma: no cover - takes() said so
            return []
        return await claim_lists(session, destination.route)

    def header(
        self,
        pending: PendingList,
        destination: Destination,
        *,
        continued: bool,
        now: datetime,
    ) -> str:
        return weekly_header(
            route=pending.route,
            week_start=pending.week_start,
            computed_at=pending.computed_at,
            videos_scored=pending.videos_scored,
            continued=continued,
            now=now,
            zone=destination.zone,
        )

    def empty(self, header: str) -> str:
        return weekly_empty(header)

    def gone(self, header: str) -> str:
        return weekly_gone(header)

    async def show(
        self,
        database: Database,
        pending: PendingList,
        destination: Destination,
        *,
        now: datetime,
    ) -> list[tuple[int, str]]:
        shown: list[tuple[int, str]] = []
        for entry in pending.entries:
            async with database.session() as session:
                evidence = await entry_evidence(
                    session,
                    entry,
                    short_max_seconds=settings.youtube_scoring_short_max_seconds,
                )
            if evidence is None:
                continue
            view = WeeklyEntryView(
                video_id=entry.video_id,
                title=evidence.title,
                channel_title=evidence.channel_title,
                short=evidence.format is YtVideoFormat.SHORT,
                started_at=evidence.started_at,
                counters=evidence.counters,
                counted_at=evidence.counted_at,
                metric=entry.metric,
                z=entry.value,
                observed=getattr(evidence.scored, entry.metric.value),
                expected=entry.expected,
                others=entry.others,
            )
            number = pending.sent + len(shown) + 1
            shown.append(
                (
                    entry.rank,
                    render_weekly_entry(
                        number, view, now=now, zone=destination.zone
                    ),
                )
            )
        return shown

    async def show_revivals(
        self,
        database: Database,
        pending: PendingList,
        destination: Destination,
        *,
        now: datetime,
    ) -> list[tuple[int, str]]:
        shown: list[tuple[int, str]] = []
        for revival in pending.revivals:
            async with database.session() as session:
                found = await revival_evidence(session, revival)
            if found is None:
                continue
            view = YtRevivalView(
                video_id=revival.video_id,
                title=found.evidence.title,
                channel_title=found.evidence.channel_title,
                started_at=found.evidence.started_at,
                start_views=found.start_views,
                start_at=revival.start_at,
                end_views=found.end_views,
                end_at=revival.end_at,
                acceleration=revival.acceleration,
                share=revival.share,
                others=revival.others,
            )
            number = pending.revivals_sent + len(shown) + 1
            shown.append(
                (
                    revival.rank,
                    render_yt_revival(
                        number,
                        view,
                        now=now,
                        zone=destination.zone,
                        heading=number == 1,
                    ),
                )
            )
        return shown

    async def entries_delivered(
        self,
        session: AsyncSession,
        list_id: int,
        ranks: Sequence[int],
        *,
        at: datetime,
    ) -> None:
        await mark_entries_delivered(session, list_id, ranks, at=at)

    async def revivals_delivered(
        self,
        session: AsyncSession,
        list_id: int,
        ranks: Sequence[int],
        *,
        at: datetime,
    ) -> None:
        await mark_revivals_delivered(session, list_id, ranks, at=at)

    async def delivered(
        self, session: AsyncSession, list_id: int, *, at: datetime
    ) -> None:
        await mark_list_delivered(session, list_id, at=at)

    async def failed(
        self, session: AsyncSession, list_id: int, *, error: str
    ) -> None:
        await mark_list_failed(session, list_id, error=error)


class TelegramLists(WeeklySource[tg_weekly.PendingList]):
    """``tg_weekly_lists``: one list a week, to Telegram's chat.

    An entry's post is read at sending as an alert's is, by
    ``alert_evidence``; who carried it is not this message's subject.
    """

    def takes(self, destination: Destination) -> bool:
        return destination.platform is Platform.TELEGRAM

    async def claim(
        self, session: AsyncSession, destination: Destination
    ) -> Sequence[tg_weekly.PendingList]:
        return await tg_weekly.claim_lists(session)

    def header(
        self,
        pending: tg_weekly.PendingList,
        destination: Destination,
        *,
        continued: bool,
        now: datetime,
    ) -> str:
        return tg_weekly_header(
            week_start=pending.week_start,
            computed_at=pending.computed_at,
            posts_scored=pending.posts_scored,
            continued=continued,
            now=now,
            zone=destination.zone,
        )

    def empty(self, header: str) -> str:
        return tg_weekly_empty(header)

    def gone(self, header: str) -> str:
        return tg_weekly_gone(header)

    async def show(
        self,
        database: Database,
        pending: tg_weekly.PendingList,
        destination: Destination,
        *,
        now: datetime,
    ) -> list[tuple[int, str]]:
        shown: list[tuple[int, str]] = []
        for entry in pending.entries:
            async with database.session() as session:
                evidence = await alert_evidence(
                    session,
                    channel_id=entry.channel_id,
                    msg_id=entry.msg_id,
                    window=timedelta(0),
                )
            if evidence is None:
                continue
            view = TgWeeklyEntryView(
                channel_title=evidence.channel_title,
                channel_username=evidence.channel_username,
                msg_id=entry.msg_id,
                published_at=evidence.published_at,
                text=evidence.text,
                kind=entry.metric.alert_kind(),
                z=entry.value,
                observed=entry.observed,
                expected=entry.expected,
                others=entry.others,
            )
            number = pending.sent + len(shown) + 1
            shown.append(
                (entry.rank, render_tg_weekly_entry(number, view, now=now))
            )
        return shown

    async def show_revivals(
        self,
        database: Database,
        pending: tg_weekly.PendingList,
        destination: Destination,
        *,
        now: datetime,
    ) -> list[tuple[int, str]]:
        shown: list[tuple[int, str]] = []
        for revival in pending.revivals:
            async with database.session() as session:
                evidence = await alert_evidence(
                    session,
                    channel_id=revival.channel_id,
                    msg_id=revival.msg_id,
                    window=timedelta(0),
                )
            if evidence is None:
                continue
            view = TgRevivalView(
                channel_title=evidence.channel_title,
                channel_username=evidence.channel_username,
                msg_id=revival.msg_id,
                published_at=evidence.published_at,
                text=evidence.text,
                acceleration=(
                    None
                    if revival.previous_pace is None
                    else revival.pace / revival.previous_pace
                ),
                share=WEEK.days * revival.pace / revival.norm,
                others=revival.others,
            )
            number = pending.revivals_sent + len(shown) + 1
            shown.append(
                (
                    revival.rank,
                    render_tg_revival(
                        number, view, now=now, heading=number == 1
                    ),
                )
            )
        return shown

    async def entries_delivered(
        self,
        session: AsyncSession,
        list_id: int,
        ranks: Sequence[int],
        *,
        at: datetime,
    ) -> None:
        await tg_weekly.mark_entries_delivered(session, list_id, ranks, at=at)

    async def revivals_delivered(
        self,
        session: AsyncSession,
        list_id: int,
        ranks: Sequence[int],
        *,
        at: datetime,
    ) -> None:
        await tg_weekly.mark_revivals_delivered(session, list_id, ranks, at=at)

    async def delivered(
        self, session: AsyncSession, list_id: int, *, at: datetime
    ) -> None:
        await tg_weekly.mark_list_delivered(session, list_id, at=at)

    async def failed(
        self, session: AsyncSession, list_id: int, *, error: str
    ) -> None:
        await tg_weekly.mark_list_failed(session, list_id, error=error)


# Each queue's platform, and its lists.
WEEKLY: dict[Platform, WeeklySource[Any]] = {
    Platform.TELEGRAM: TelegramLists(),
    Platform.YOUTUBE: YoutubeLists(),
}


async def _deliver_weekly[L: WeeklyPending](
    database: Database,
    source: WeeklySource[L],
    destination: Destination,
    sender: Sender,
    stats: BotStats,
    *,
    now: datetime,
) -> None:
    """Send this destination's undelivered weekly lists, oldest week first.

    Only outside quiet hours: a list computed at night by a run catching
    up waits for the morning. It is no alert, so the cap does not count it
    and the digest does not take it.
    """
    if not source.takes(destination) or destination.is_quiet(now):
        return
    async with database.session() as session:
        claimed = await source.claim(session, destination)
    for pending in claimed:
        await _send_list(
            database, source, pending, destination, sender, stats, now=now
        )


# What an offer's channel may be for its card to go out: not yet reviewed
# some other way.
OFFERABLE = (ChannelStatus.CANDIDATE, ChannelStatus.MAYBE)


async def _deliver_offers(
    database: Database,
    destination: Destination,
    sender: Sender,
    stats: BotStats,
    *,
    now: datetime,
) -> None:
    """Send Telegram's undelivered rising offers, a card each, in order.

    Only to Telegram's chat and outside its quiet hours; no alert, so
    neither the cap nor the digest counts it. A card that fails counts an
    attempt and ends this pass's try, so that the cards after it are not
    sent ahead of it. An offer whose channel was reviewed some other way,
    or lost its username, before its card went is closed unsent.
    """
    if destination.platform is not Platform.TELEGRAM or destination.is_quiet(
        now
    ):
        return
    async with database.session() as session:
        claimed = await claim_offers(session)
    for offer in claimed:
        if offer.status not in OFFERABLE or not offer.username:
            logger.info(
                "rising offer %d closed unsent: its channel was reviewed "
                "or has no username",
                offer.id,
            )
            async with database.session() as session:
                await mark_offer_delivered(
                    session, offer.id, at=datetime.now(UTC)
                )
            continue
        text = await _card(database, offer, offer.username, destination)
        try:
            await sender.send(
                text,
                destination=destination,
                preview_url=channel_link(offer.username),
                keyboard=first_step(offer.id),
            )
        except Exception as exc:
            # Everything, as for an alert: a card that cannot be sent
            # waits, and the bot goes on.
            logger.warning(
                "could not deliver rising offer %d to %s",
                offer.id,
                destination.key,
                exc_info=True,
            )
            async with database.session() as session:
                await mark_offer_failed(
                    session, offer.id, error=f"{type(exc).__name__}: {exc}"
                )
            stats.failed += 1
            return
        async with database.session() as session:
            await mark_offer_delivered(session, offer.id, at=datetime.now(UTC))
        stats.offers += 1


async def _card(
    database: Database,
    offer: PendingOffer,
    username: str,
    destination: Destination,
) -> str:
    """An offer's card, with the seed posts of its window read now."""
    window = timedelta(days=settings.rising_window_days)
    async with database.session() as session:
        posts = await card_posts(
            session,
            offer.channel_id,
            since=offer.offered_at - window,
            until=offer.offered_at,
        )
    return render_card(
        CardView(
            username=username,
            title=offer.title,
            families=offer.families,
            families_before=offer.families_before,
            first_in_window=offer.first_in_window,
            posts=posts,
        ),
        window_days=settings.rising_window_days,
        zone=destination.zone,
    )


async def _deliver_yt_offers(
    database: Database,
    destination: Destination,
    sender: Sender,
    stats: BotStats,
    *,
    now: datetime,
) -> None:
    """Send this topic's undelivered YouTube rising offers, a card each,
    in order.

    Only outside this topic's quiet hours; no alert, so neither the cap
    nor the digest counts it. A card that fails counts an attempt and
    ends this pass's try, so the cards after it are not sent ahead of
    it. An offer whose channel was reviewed some other way before its
    card went is closed unsent. Each topic claims its own offers — the
    offer's, by its payload's language when that names one — so a topic
    that refuses fails the send and nothing of the offer goes to any
    other topic or chat.
    """
    if (
        destination.platform is not Platform.YOUTUBE
        or destination.route is None
        or destination.is_quiet(now)
    ):
        return
    async with database.session() as session:
        claimed = await claim_yt_offers(session, destination.route)
    for offer in claimed:
        if offer.status not in OFFERABLE:
            logger.info(
                "YouTube rising offer %d closed unsent: its channel was "
                "reviewed some other way",
                offer.id,
            )
            async with database.session() as session:
                await mark_yt_offer_delivered(
                    session, offer.id, at=datetime.now(UTC)
                )
            continue
        view = read_channel(offer.payload)
        try:
            await sender.send(
                _yt_card(offer, view, destination),
                destination=destination,
                preview_url=yt_channel_link(view, offer.channel_id),
                keyboard=yt_first_step(offer.id),
            )
        except Exception as exc:
            # Everything, as for Telegram's cards: one that cannot be
            # sent waits, and the bot goes on.
            logger.warning(
                "could not deliver YouTube rising offer %d to %s",
                offer.id,
                destination.key,
                exc_info=True,
            )
            async with database.session() as session:
                await mark_yt_offer_failed(
                    session, offer.id, error=f"{type(exc).__name__}: {exc}"
                )
            stats.failed += 1
            return
        async with database.session() as session:
            await mark_yt_offer_delivered(
                session, offer.id, at=datetime.now(UTC)
            )
        stats.offers += 1


def _yt_card(
    offer: YtPendingOffer,
    view: ChannelView,
    destination: Destination,
) -> str:
    """A YouTube offer's card: the channel's own payload as read at
    sending, shaped with the evidence the ranking counted."""
    return render_link_card(
        LinkCardView(
            channel_id=offer.channel_id,
            channel=view,
            families=offer.families or 0,
            families_before=offer.families_before or 0,
            first_in_window=offer.first_in_window,
        ),
        window_days=settings.rising_window_days,
        zone=destination.zone,
    )


# What a claimed family card is once drawn, on either platform: ready to
# go, or closed because its question went before it did.
@dataclass(frozen=True, slots=True)
class _Drawn:
    """A family card the pass drew: its text and its buttons, or nothing
    to send where it is closed."""

    id: int
    text: str = ""
    keyboard: Keyboard | None = None
    closed: bool = False
    # A candidate's card goes under its pair's, where that message is
    # known: a reply, which keeps the topic.
    reply_to: int | None = None
    # Of a pair across the platforms a candidate is of either platform:
    # whether the reviewed channel is YouTube's, which says where its
    # card's delivery and decision are recorded.
    youtube: bool = False


@dataclass(frozen=True, slots=True)
class _Retired:
    """A sent card that lost its question: drawn again as it would be
    drawn now, with the line that says so under it."""

    id: int
    message_id: int
    text: str


type _Mark = Callable[
    [AsyncSession, _Drawn, datetime, int | None], Awaitable[None]
]
type _Fail = Callable[[AsyncSession, _Drawn, str], Awaitable[None]]
type _Due = Callable[
    [AsyncSession, YtAlertRoute | None], Awaitable[Sequence[_Drawn]]
]


@dataclass(frozen=True, slots=True)
class _Families:
    """One source's family offers as the pass reaches them — the cards
    drawn, the records written — so that the pass is written once: a
    platform's pairs', or the pairs across the platforms'."""

    offers: family.Offers
    said: str
    due_reviews: _Due
    review_sent: _Mark
    review_failed: _Fail
    due_cards: _Due
    card_sent: _Mark
    card_failed: _Fail
    retired: Callable[
        [AsyncSession, YtAlertRoute | None, int], Awaitable[Sequence[_Retired]]
    ]
    card_lost: Callable[[AsyncSession, int, datetime], Awaitable[None]]


def _tg_named(
    side: tg_families.Side | cross_families.TelegramSide, channel_id: int
) -> family.Named:
    """A Telegram channel as a family card names it: by its username,
    linked; where its resolution gave it none, by its title, which has no
    link to give; by its id where it has neither."""
    if side.username:
        return family.Named(
            name=f"@{side.username}",
            channel_id=channel_id,
            link=channel_link(side.username),
            also=f"«{side.title}»" if side.title else None,
        )
    return family.Named(
        name=f"«{side.title}»" if side.title else None,
        channel_id=channel_id,
        no_username=bool(side.title),
    )


def _yt_named(
    side: yt_families.Side | cross_families.YoutubeSide, channel_id: str
) -> family.Named:
    """A YouTube channel as a family card names it: by its title, linked
    to its channel; by its id where no payload holds a title — for a
    channel the inventory does not hold, which has neither."""
    view = read_channel(side.payload)
    return family.Named(
        name=view.title,
        channel_id=channel_id,
        link=yt_channel_link(view, channel_id),
        also=f"@{view.handle}" if view.handle else None,
    )


async def _tg_due_reviews(
    session: AsyncSession, route: YtAlertRoute | None
) -> Sequence[_Drawn]:
    """Telegram's candidate's cards that are due, as the pass sends them:
    one whose channel was reviewed some other way drawn closed."""
    return [
        _Drawn(
            review.id,
            family.render_review(
                _tg_named(review.channel, review.review_channel_id),
                _tg_named(review.other, review.other_channel_id),
            ),
            family.first_step(review.id),
            reply_to=review.message_id,
        )
        if not review.reviewed_elsewhere
        else _Drawn(review.id, closed=True)
        for review in await tg_families.claim_reviews(session)
    ]


async def _tg_due_cards(
    session: AsyncSession, route: YtAlertRoute | None
) -> Sequence[_Drawn]:
    """Telegram's pairs' cards that are due, as the pass sends them: one
    whose pair no longer awaits review, or is one family now, drawn
    closed; one with no seed on a side left out, as the review list
    leaves it."""
    return [
        _tg_pair(card)
        if card.decision is AffiliationDecision.PENDING and not card.one_family
        else _Drawn(card.id, closed=True)
        for card in await tg_families.claim_cards(session)
        if card.has_seed
    ]


def _tg_pair(card: tg_families.Card) -> _Drawn:
    """A Telegram pair's card, as the pass sends it."""
    return _Drawn(
        card.id,
        family.render_tg_pair(
            _tg_named(card.a, card.channel_a),
            _tg_named(card.b, card.channel_b),
            card.evidence,
        ),
        family.pair_step(card.id),
    )


def _tg_retired(
    session: AsyncSession, route: YtAlertRoute | None, limit: int
) -> Awaitable[Sequence[_Retired]]:
    """Telegram's sent cards that lost their question, strongest first as
    they were sent, at most ``limit``."""
    return _retiring(tg_families.stale_cards(session), _tg_pair, limit)


async def _yt_due_reviews(
    session: AsyncSession, route: YtAlertRoute | None
) -> Sequence[_Drawn]:
    """This topic's YouTube candidate's cards that are due, as the pass
    sends them: one whose channel was reviewed some other way drawn
    closed."""
    assert route is not None
    return [
        _Drawn(
            review.id,
            family.render_review(
                _yt_named(review.channel, review.review_channel_id),
                _yt_named(review.other, review.other_channel_id),
            ),
            family.first_step(review.id, family.Offers.YOUTUBE),
            reply_to=review.message_id,
        )
        if not review.reviewed_elsewhere
        else _Drawn(review.id, closed=True)
        for review in await yt_families.claim_reviews(session, route)
    ]


async def _yt_due_cards(
    session: AsyncSession, route: YtAlertRoute | None
) -> Sequence[_Drawn]:
    """This topic's YouTube pairs' cards that are due, as the pass sends
    them: one whose pair no longer awaits review, or is one family now,
    drawn closed; one with no seed on a side left out, as the review list
    leaves it."""
    assert route is not None
    return [
        _yt_pair(card)
        if card.decision is AffiliationDecision.PENDING and not card.one_family
        else _Drawn(card.id, closed=True)
        for card in await yt_families.claim_cards(session, route)
        if card.has_seed
    ]


def _yt_pair(card: yt_families.Card) -> _Drawn:
    """A YouTube pair's card, as the pass sends it."""
    return _Drawn(
        card.id,
        family.render_yt_pair(
            _yt_named(card.a, card.channel_a),
            _yt_named(card.b, card.channel_b),
            card.evidence,
        ),
        family.pair_step(card.id, family.Offers.YOUTUBE),
    )


def _yt_retired(
    session: AsyncSession, route: YtAlertRoute | None, limit: int
) -> Awaitable[Sequence[_Retired]]:
    """YouTube's sent cards that lost their question, strongest first as
    they were sent, at most ``limit``."""
    assert route is not None
    return _retiring(yt_families.stale_cards(session, route), _yt_pair, limit)


# --- the pairs across the platforms ---------------------------------------


async def _cross_due_reviews(
    session: AsyncSession, route: YtAlertRoute | None
) -> Sequence[_Drawn]:
    """The candidate's cards of the pairs across the platforms that are
    due, as the pass sends them: a candidate's of either platform, its
    buttons the reviewed channel's platform's; one whose channel was
    reviewed some other way drawn closed."""
    drawn: list[_Drawn] = []
    for review in await cross_families.claim_reviews(session):
        youtube = review.platform == "yt"
        channel = (
            _yt_named(review.youtube, str(review.review_channel_id))
            if youtube
            else _tg_named(review.telegram, int(review.review_channel_id))
        )
        other = (
            _tg_named(review.telegram, int(review.other_channel_id))
            if youtube
            else _yt_named(review.youtube, str(review.other_channel_id))
        )
        drawn.append(
            _Drawn(
                review.id,
                family.render_review(channel, other),
                family.first_step(
                    review.id, family.Offers.CROSS, youtube=youtube
                ),
                reply_to=review.message_id,
                youtube=youtube,
            )
            if not review.reviewed_elsewhere
            else _Drawn(review.id, closed=True, youtube=youtube)
        )
    return drawn


async def _cross_due_cards(
    session: AsyncSession, route: YtAlertRoute | None
) -> Sequence[_Drawn]:
    """The pairs across the platforms' cards that are due, as the pass
    sends them: one whose pair no longer awaits review, or is one family
    now, drawn closed; one with no seed on a side left out, as the review
    list leaves it."""
    return [
        _cross_pair(card)
        if card.decision is AffiliationDecision.PENDING and not card.one_family
        else _Drawn(card.id, closed=True)
        for card in await cross_families.claim_cards(session)
        if card.has_seed
    ]


def _cross_pair(card: cross_families.Card) -> _Drawn:
    """A pair across the platforms' card, as the pass sends it."""
    return _Drawn(
        card.id,
        family.render_cross_pair(
            _tg_named(card.telegram, card.tg_channel_id),
            _yt_named(card.youtube, card.yt_channel_id),
            card.evidence,
            (card.joins_tg, card.joins_yt),
        ),
        family.pair_step(card.id, family.Offers.CROSS),
    )


def _cross_retired(
    session: AsyncSession, route: YtAlertRoute | None, limit: int
) -> Awaitable[Sequence[_Retired]]:
    """The pairs across the platforms' sent cards that lost their
    question, strongest first as they were sent, at most ``limit``."""
    return _retiring(cross_families.stale_cards(session), _cross_pair, limit)


async def _retiring(
    stale: Awaitable[
        Sequence[tg_families.Card | yt_families.Card | cross_families.Card]
    ],
    draw: Callable[[Any], _Drawn],
    limit: int,
) -> Sequence[_Retired]:
    """The cards that lost their question, each drawn again with the line
    that says so under it. Its own decision's line wins: a pair decided
    some other way is said so, whatever its channels are."""
    retired: list[_Retired] = []
    for card in await stale:
        line = family.closed_line(card.decision, one_family=card.one_family)
        if line is None or card.message_id is None:
            continue
        retired.append(
            _Retired(card.id, card.message_id, f"{draw(card).text}\n\n{line}")
        )
        if len(retired) >= limit:
            break
    return retired


# A candidate's card has two senders: the press that asked for it, and a
# pass retrying a send that failed. Each reads the card as due, then sends
# it and marks it — so two at once would each read it due, and the
# candidate would get two cards. They take turns, and the second finds the
# card marked. The turn belongs to the event loop it is taken on: one, for
# as long as the bot runs.
_family_turns: dict[asyncio.AbstractEventLoop, asyncio.Lock] = {}


def _family_turn() -> asyncio.Lock:
    """The turn the candidate's cards are sent on, in the running loop."""
    loop = asyncio.get_running_loop()
    if loop not in _family_turns:
        _family_turns[loop] = asyncio.Lock()
    return _family_turns[loop]


_TELEGRAM_FAMILIES = _Families(
    offers=family.Offers.TELEGRAM,
    said="telegram",
    due_reviews=_tg_due_reviews,
    review_sent=lambda session, card, at, message_id: (
        tg_families.mark_review_sent(
            session, card.id, at=at, message_id=message_id
        )
    ),
    review_failed=lambda session, card, error: tg_families.mark_review_failed(
        session, card.id, error=error
    ),
    due_cards=_tg_due_cards,
    card_sent=lambda session, card, at, message_id: tg_families.mark_card_sent(
        session, card.id, at=at, message_id=message_id
    ),
    card_failed=lambda session, card, error: tg_families.mark_card_failed(
        session, card.id, error=error
    ),
    retired=_tg_retired,
    card_lost=lambda session, offer_id, at: tg_families.mark_card_lost(
        session, offer_id, at=at
    ),
)

_YOUTUBE_FAMILIES = _Families(
    offers=family.Offers.YOUTUBE,
    said="youtube",
    due_reviews=_yt_due_reviews,
    review_sent=lambda session, card, at, message_id: (
        yt_families.mark_review_sent(
            session, card.id, at=at, message_id=message_id
        )
    ),
    review_failed=lambda session, card, error: yt_families.mark_review_failed(
        session, card.id, error=error
    ),
    due_cards=_yt_due_cards,
    card_sent=lambda session, card, at, message_id: yt_families.mark_card_sent(
        session, card.id, at=at, message_id=message_id
    ),
    card_failed=lambda session, card, error: yt_families.mark_card_failed(
        session, card.id, error=error
    ),
    retired=_yt_retired,
    card_lost=lambda session, offer_id, at: yt_families.mark_card_lost(
        session, offer_id, at=at
    ),
)

_CROSS_FAMILIES = _Families(
    offers=family.Offers.CROSS,
    said="cross",
    due_reviews=_cross_due_reviews,
    # A review of either platform: written in the group of the one the
    # reviewed channel is of.
    review_sent=lambda session, card, at, message_id: (
        cross_families.mark_review_sent(
            session,
            card.id,
            platform="yt" if card.youtube else "tg",
            at=at,
            message_id=message_id,
        )
    ),
    review_failed=lambda session, card, error: (
        cross_families.mark_review_failed(
            session,
            card.id,
            platform="yt" if card.youtube else "tg",
            error=error,
        )
    ),
    due_cards=_cross_due_cards,
    card_sent=lambda session, card, at, message_id: (
        cross_families.mark_card_sent(
            session, card.id, at=at, message_id=message_id
        )
    ),
    card_failed=lambda session, card, error: cross_families.mark_card_failed(
        session, card.id, error=error
    ),
    retired=_cross_retired,
    card_lost=lambda session, offer_id, at: cross_families.mark_card_lost(
        session, offer_id, at=at
    ),
)


def _families_of(destination: Destination) -> tuple[_Families, ...]:
    """The family offers a destination takes, in the order it sends them:
    to Telegram's destination its own pairs' and then the pairs across the
    platforms' — a pair of which always has a Telegram channel; to a topic
    of YouTube's chat YouTube's pairs'. Nothing where this destination
    takes none."""
    if destination.platform is Platform.TELEGRAM:
        return _TELEGRAM_FAMILIES, _CROSS_FAMILIES
    if (
        destination.platform is Platform.YOUTUBE
        and destination.route is not None
    ):
        return (_YOUTUBE_FAMILIES,)
    return ()


async def _deliver_family_cards(
    database: Database,
    destination: Destination,
    sender: Sender,
    stats: BotStats,
    *,
    now: datetime,
) -> None:
    """Send this destination's possible families, raised by the unattended
    detection: each source's candidate's cards, then its pairs'.

    A candidate's card was asked for by a press — the operator's own act
    — and goes whatever the hour, under its pair's card where that
    message is known; one whose channel was reviewed some other way in
    the meantime is closed unsent. It goes on the turn a press takes too
    (``_family_turn``).

    A pair's cards go outside quiet hours only, strongest first, with no
    bound: there is no ceiling on a day. A pair decided some other way,
    or made one family, before its card went is closed unsent; one with
    no seed on a side any more waits, as the review list drops it. On
    Telegram a card also waits for a channel that has no identity yet and
    was never tried — the claim leaves it out, and the poll loop resolves
    the channel ahead of its ranking; one that was tried and failed is
    sent naming the channel by its id. A YouTube channel the inventory
    does not hold waits for nothing: its card names it by its id.

    Telegram's pairs go to Telegram's destination, and the pairs across
    the platforms after them, whatever the language of a YouTube seed on a
    side. A YouTube pair goes to the Russian topic when a seed on a side
    is `ru` and to the English one otherwise, each topic claiming its own.
    """
    for families in _families_of(destination):
        await _send_family_reviews(
            database, destination, sender, stats, families
        )
        if destination.is_quiet(now):
            continue
        async with database.session() as session:
            cards = await families.due_cards(session, destination.route)
        for card in cards:
            if card.closed:
                logger.info(
                    "family card %d (%s) closed unsent: its pair was decided "
                    "or made one family some other way",
                    card.id,
                    families.said,
                )
        await _send_family_cards(
            database,
            destination,
            sender,
            stats,
            cards,
            said=families.said,
            mark=families.card_sent,
            fail=families.card_failed,
        )


async def _send_family_reviews(
    database: Database,
    destination: Destination,
    sender: Sender,
    stats: BotStats,
    families: _Families,
    *,
    offer_id: int | None = None,
) -> None:
    """The candidate's cards due to this destination, sent on the turn of
    ``_family_turn``: read, sent and marked before another sender
    reads one due. A pass sends every one, closing unsent a card whose
    channel was reviewed some other way; a press, with ``offer_id``,
    sends the card it asked for alone, and none where that one is not
    due here."""
    async with _family_turn():
        async with database.session() as session:
            due = await families.due_reviews(session, destination.route)
        if offer_id is not None:
            due = [
                card for card in due if card.id == offer_id and not card.closed
            ]
        for card in due:
            if card.closed:
                logger.info(
                    "family card %d (%s) closed unsent: its channel was "
                    "reviewed some other way",
                    card.id,
                    families.said,
                )
        await _send_family_cards(
            database,
            destination,
            sender,
            stats,
            due,
            said=families.said,
            mark=families.review_sent,
            fail=families.review_failed,
        )


async def send_family_review(
    database: Database,
    destination: Destination,
    sender: Sender,
    offer_id: int,
    *,
    offers: family.Offers,
) -> None:
    """Send the candidate's card a press on a pair's card just asked for,
    on the offers the press is on — its id alone would name an offer of
    another source's as well.

    Whatever the hour — the operator's own act — and under the pair's
    card, as a later pass would send it: the same drawing and the same
    records, and the same turn, so a send that fails counts an attempt on
    the card and the pass sends it later, once. Nothing is sent where the
    card is not due to this destination: its channel was reviewed some
    other way in the meantime, or it belongs to another topic.
    """
    families = next(
        (one for one in _families_of(destination) if one.offers is offers),
        None,
    )
    if families is None:
        return
    await _send_family_reviews(
        database, destination, sender, BotStats(), families, offer_id=offer_id
    )


async def _send_family_cards(
    database: Database,
    destination: Destination,
    sender: Sender,
    stats: BotStats,
    drawn: Sequence[_Drawn],
    *,
    said: str,
    mark: _Mark,
    fail: _Fail,
) -> None:
    """Send the family cards drawn, in order, and record each as it goes.

    No alert, so neither the cap nor the digest counts them; whether
    quiet hours hold them is the caller's. A card drawn closed is
    recorded as sent without a message. A card that fails counts an
    attempt and ends this pass's try, so that the cards after it are not
    sent ahead of it.

    Sent with no link preview: a card of two links previews neither.
    """
    for card in drawn:
        if card.closed:
            async with database.session() as session:
                await mark(session, card, datetime.now(UTC), None)
            continue
        try:
            message_id = await sender.send(
                card.text,
                destination=destination,
                preview=False,
                keyboard=card.keyboard,
                reply_to=card.reply_to,
            )
        except Exception as exc:
            # Everything, as for a rising card: one that cannot be sent
            # waits, and the bot goes on.
            logger.warning(
                "could not deliver family card %d (%s) to %s",
                card.id,
                said,
                destination.key,
                exc_info=True,
            )
            async with database.session() as session:
                await fail(session, card, f"{type(exc).__name__}: {exc}"[:500])
            stats.failed += 1
            return
        async with database.session() as session:
            await mark(session, card, datetime.now(UTC), message_id)
        stats.families += 1


async def _close_family_cards(
    database: Database,
    destination: Destination,
    sender: Sender,
    stats: BotStats,
) -> None:
    """Retire this destination's sent family cards that lost their
    question: nothing decided on them, and their pair decided some other
    way or made one family.

    An edit, and not a message: nothing arrives in the chat, so this
    waits for no quiet hour and is counted nowhere but the bot's own
    line. Each card is drawn again as it would be drawn now — the Bot API
    gives a bot no way to read a message's text back without a press on
    it — and the line saying its question is closed goes under it; one
    edit sets the text and takes the buttons off. At most ``BATCH`` a
    pass. Each is marked on its offer once the edit is answered, so no
    message is edited twice.

    A failure as the top-comments button's, and for the same reasons: one
    card's failure must not hold another's, so it stays due for the next
    pass; a message the chat no longer holds — deleted by hand — is given
    up and marked, so that it is not asked for on every pass for ever.
    """
    for families in _families_of(destination):
        async with database.session() as session:
            due = await families.retired(session, destination.route, BATCH)
        for card in due:
            try:
                outcome = await sender.close_card(
                    destination, card.message_id, card.text
                )
            except Exception:
                logger.warning(
                    "could not close family card %d (%s)",
                    card.id,
                    families.said,
                    exc_info=True,
                )
                stats.failed += 1
                continue
            if outcome is Edit.GONE:
                logger.info(
                    "the message of family card %d (%s) is gone; its closing "
                    "is given up",
                    card.id,
                    families.said,
                )
                stats.given_up += 1
            else:
                stats.closed += 1
            async with database.session() as session:
                await families.card_lost(session, card.id, datetime.now(UTC))


# What one item of a list's parts is: an entry, a second wind entry, or the
# one line that says nothing sped up.
ENTRY, REVIVAL, NONE = "entry", "revival", "none"


async def _send_list[L: WeeklyPending](
    database: Database,
    source: WeeklySource[L],
    pending: L,
    destination: Destination,
    sender: Sender,
    stats: BotStats,
    *,
    now: datetime,
) -> None:
    """One list, in parts; each part's items marked as it goes.

    A part that fails counts an attempt on the list and ends this pass's
    try, so that what follows is not sent ahead of it; the next pass
    resumes with it, under a header that says the list continues. An entry
    whose post or video went before it was sent is left out, and the
    numbering closes up.

    The second wind follows the entries, for a list computed while it was
    switched on; with nothing in it, one line says so. A list whose own
    entries are none, or gone, says that under its header, and its second
    wind follows.
    """

    def header(*, continued: bool) -> str:
        return source.header(
            pending, destination, continued=continued, now=now
        )

    shown = await source.show(database, pending, destination, now=now)
    items: list[tuple[str, int, str]] = [
        (ENTRY, rank, text) for rank, text in shown
    ]
    if pending.second_wind_shown:
        revived = await source.show_revivals(
            database, pending, destination, now=now
        )
        items += [(REVIVAL, rank, text) for rank, text in revived]
        if not revived and pending.revivals_sent == 0:
            items.append((NONE, 0, SECOND_WIND_NONE))

    started = pending.sent > 0 or pending.revivals_sent > 0
    first = header(continued=started)
    if not shown and not started:
        # Nothing of the list went yet and none of its entries is left: an
        # empty week is said, and so is a list whose every entry went
        # before it could be sent — with its second wind after, if any.
        head = header(continued=False)
        first = source.gone(head) if pending.entries else source.empty(head)

    if not items:
        # What is left of a list whose first part went is nothing to say.
        if not started and not await _send_part(
            database, source, pending, destination, sender, stats, first
        ):
            return
        async with database.session() as session:
            await source.delivered(session, pending.id, at=datetime.now(UTC))
        stats.lists += 1
        return

    parts = message_parts(
        [text for _, _, text in items],
        first=first,
        later=header(continued=True),
    )
    for part in parts:
        if not await _send_part(
            database, source, pending, destination, sender, stats, part.text
        ):
            return
        carried = [items[index] for index in part.entries]
        async with database.session() as session:
            await source.entries_delivered(
                session,
                pending.id,
                [rank for kind, rank, _ in carried if kind == ENTRY],
                at=datetime.now(UTC),
            )
            await source.revivals_delivered(
                session,
                pending.id,
                [rank for kind, rank, _ in carried if kind == REVIVAL],
                at=datetime.now(UTC),
            )
    async with database.session() as session:
        await source.delivered(session, pending.id, at=datetime.now(UTC))
    stats.lists += 1


async def _send_part[L: WeeklyPending](
    database: Database,
    source: WeeklySource[L],
    pending: L,
    destination: Destination,
    sender: Sender,
    stats: BotStats,
    text: str,
) -> bool:
    """Send one message of a list; a failure counted on the list."""
    try:
        await sender.send(text, destination=destination, preview=False)
    except Exception as exc:
        # Everything, as for an alert: a list that cannot be sent waits,
        # and the bot goes on.
        logger.warning(
            "could not deliver %s weekly list %d to %s",
            destination.platform.value,
            pending.id,
            destination.key,
            exc_info=True,
        )
        async with database.session() as session:
            await source.failed(
                session, pending.id, error=f"{type(exc).__name__}: {exc}"
            )
        stats.failed += 1
        return False
    return True


async def run_bot(
    database: Database,
    sender: Sender,
    *,
    stop: asyncio.Event | None = None,
    stats: BotStats | None = None,
) -> BotStats:
    """Deliver alerts until stopped.

    The poll interval is the only thing keeping this correct.
    """
    stats = stats if stats is not None else BotStats()
    stop = stop or asyncio.Event()

    while not stop.is_set():
        await deliver_once(database, sender, stats)
        with suppress(TimeoutError):
            await asyncio.wait_for(
                stop.wait(), timeout=settings.alert_poll_seconds
            )

    return stats


async def supervise(
    siblings: Sequence[asyncio.Task[Any]], *, stop: asyncio.Event
) -> None:
    """Wait until any sibling finishes, then ask the rest to stop.

    **Returning is the point, including when a sibling returns by
    raising.** The bot runs delivery and the aiogram handlers as
    siblings, and waiting only on ``stop`` made a dead one invisible: if
    delivery raised, its exception sat unread inside a task object
    nobody awaited until shutdown — and because that object stayed
    referenced, even asyncio's "Task exception was never retrieved"
    never fired. The process kept answering ``/status``, systemd kept
    reporting ``active``, and alerts piled up undelivered for hours in
    complete silence. Silence is this system's healthy state, so it is
    the one failure mode it cannot afford to have.

    This only ends the waiting. The caller must then await each task, so
    that whatever killed a sibling is raised rather than discarded, and
    the process exits non-zero for ``Restart=always`` to act on.
    """
    halted = asyncio.create_task(stop.wait())
    try:
        await asyncio.wait(
            [*siblings, halted], return_when=asyncio.FIRST_COMPLETED
        )
    finally:
        # Set unconditionally: a sibling that died has already stopped
        # doing its half, and leaving the other half running would be a
        # bot that receives commands and delivers nothing — precisely
        # the state this exists to end.
        stop.set()
        halted.cancel()
        with suppress(asyncio.CancelledError):
            await halted
