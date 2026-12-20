"""The two alert queues, behind the one interface delivery needs.

Telegram's queue references the posts it collected; YouTube's, the
readings of videos it tracks. Everything about *how* an alert reaches a
chat — claiming, the cap, quiet hours, the digest, the retry — is the same
for both and lives once, in ``bot/app.py``. What differs lives here: which
rows a destination claims, how an alert reads, and what "excluded" means
for a queue that has it.

The delivery path stays kind-blind and, now, platform-blind: only the
wording looks at what an alert is about.
"""

from abc import ABC, abstractmethod
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Literal, Protocol

from sqlalchemy.ext.asyncio import AsyncSession

from itgraph.bot.destinations import Destination, Platform
from itgraph.bot.render import (
    Carrier,
    SummaryLine,
    render_cascade,
    render_spike,
    render_tg_summary_entry,
    render_tg_top_comments,
    render_youtube,
    render_yt_summary_entry,
    render_yt_top_comments,
)
from itgraph.config import settings
from itgraph.db import tg_alerts as tg
from itgraph.db import yt_alerts as yt
from itgraph.db.alert_buttons import (
    DuePost,
    DueVideo,
    due_posts,
    due_videos,
    mark_post_button,
    mark_video_button,
)
from itgraph.db.models import (
    Alert,
    AlertDelivery,
    AlertKind,
    YtAlert,
    YtAlertDelivery,
    YtAlertKind,
    YtAlertRoute,
)
from itgraph.db.session import Database
from itgraph.db.tg_comments import load_post_comments
from itgraph.db.yt_comments import load_video_comments

__all__ = [
    "Delivery",
    "Due",
    "Pending",
    "Queue",
    "SummaryEdit",
    "TelegramQueue",
    "YoutubeQueue",
]

type Delivery = Literal["direct", "digest"]


class Pending(Protocol):
    """What delivery needs to know of a claimed alert, whichever queue."""

    @property
    def id(self) -> int: ...

    @property
    def raised_at(self) -> datetime: ...


class Due(Protocol):
    """What the pass needs to know of an alert due the top-comments button
    under the message that carried it, whichever queue."""

    @property
    def alert_id(self) -> int: ...

    @property
    def message_id(self) -> int: ...


@dataclass(frozen=True, slots=True)
class SummaryEdit:
    """One edit that writes a summary into the message that carried an
    alert: the alert, that message, and the text it is to carry — or
    ``None``, where the alert can no longer be drawn, what it is about
    being gone."""

    alert_id: int
    message_id: int
    text: str | None


class Queue[P: Pending, D: Due](ABC):
    """One platform's alerts, as delivery sees them, the top-comments
    buttons their posts or videos are due under the messages that carried
    them, and the summaries due to be written into those messages."""

    platform: Platform

    async def exclude(self, session: AsyncSession, *, at: datetime) -> int:
        """Close what no destination takes. Nothing, unless a queue has
        a reason to exclude."""
        return 0

    @abstractmethod
    async def claim(
        self,
        session: AsyncSession,
        destination: Destination,
        *,
        held: bool,
        limit: int | None,
    ) -> Sequence[P]: ...

    @abstractmethod
    async def hold(
        self, session: AsyncSession, ids: Sequence[int], *, at: datetime
    ) -> None: ...

    @abstractmethod
    async def delivered(
        self,
        session: AsyncSession,
        ids: Sequence[int],
        destination: Destination,
        *,
        delivery: Delivery,
        at: datetime,
        message_id: int,
    ) -> None:
        """Record the delivery and the message that carried it."""

    @abstractmethod
    async def failed(
        self, session: AsyncSession, ids: Sequence[int], *, error: str
    ) -> None: ...

    @abstractmethod
    async def sent_directly_since(
        self,
        session: AsyncSession,
        destination: Destination,
        *,
        since: datetime,
    ) -> int: ...

    @abstractmethod
    async def settle(self, session: AsyncSession, *, at: datetime) -> None: ...

    @abstractmethod
    async def render(
        self,
        database: Database,
        alert: P,
        destination: Destination,
        *,
        now: datetime,
    ) -> str | None:
        """The alert as text, or ``None`` if what it is about is gone."""

    @abstractmethod
    async def summary_entries(
        self,
        database: Database,
        destination: Destination,
        *,
        start: datetime,
        end: datetime,
    ) -> list[SummaryLine]:
        """The alerts sent directly here inside ``[start, end)`` as the
        day summary's lines, ordered by publication time.

        Evidence is read as the queues read it; an alert whose post or
        video went before the summary is left out, as a digest leaves
        it out."""

    @abstractmethod
    async def buttons(
        self, session: AsyncSession, destination: Destination, *, limit: int
    ) -> Sequence[D]:
        """This destination's alerts due the top-comments button under
        their messages, the reading that has waited longest first."""

    @abstractmethod
    async def top_comments(
        self, database: Database, alert_id: int
    ) -> str | None:
        """The message a press on an alert's top-comments button sends:
        the top comments of its post or video as they are now, or ``None``
        where nothing is left to show or the alert is gone."""

    @abstractmethod
    async def buttoned(
        self, session: AsyncSession, due: D, *, at: datetime
    ) -> None:
        """Record that the alert's message got its button, or was given
        up."""

    async def summaries(
        self, database: Database, destination: Destination, *, limit: int
    ) -> Sequence[SummaryEdit]:
        """The edits that write a stored summary into the messages of this
        destination's alerts, the delivery that has waited longest first.
        Nothing: a post has no summary, unless a queue's videos do."""
        return ()

    async def summary_written(
        self, session: AsyncSession, alert_id: int, *, at: datetime
    ) -> None:
        """Record that the alert's message was edited for a summary, or
        was given up. Nothing to record where no alert is due one."""


class TelegramQueue(Queue[tg.PendingAlert, DuePost]):
    """``tg_alerts``: one destination, the chat Telegram's alerts always had."""

    platform = Platform.TELEGRAM

    async def claim(
        self,
        session: AsyncSession,
        destination: Destination,
        *,
        held: bool,
        limit: int | None,
    ) -> Sequence[tg.PendingAlert]:
        return await tg.claim_undelivered(session, limit=limit, held=held)

    async def hold(
        self, session: AsyncSession, ids: Sequence[int], *, at: datetime
    ) -> None:
        await tg.hold_alerts(session, ids, at=at)

    async def delivered(
        self,
        session: AsyncSession,
        ids: Sequence[int],
        destination: Destination,
        *,
        delivery: Delivery,
        at: datetime,
        message_id: int,
    ) -> None:
        await tg.mark_delivered(
            session,
            ids,
            delivery=AlertDelivery(delivery),
            at=at,
            message_id=message_id,
        )

    async def failed(
        self, session: AsyncSession, ids: Sequence[int], *, error: str
    ) -> None:
        await tg.mark_failed(session, ids, error=error)

    async def buttons(
        self, session: AsyncSession, destination: Destination, *, limit: int
    ) -> Sequence[DuePost]:
        return await due_posts(session, limit=limit)

    async def top_comments(
        self, database: Database, alert_id: int
    ) -> str | None:
        """The top comments of the alert's post as the loader works them
        out now, the channel named as an alert names it. The evidence is
        read in the same session as the top, so the two describe one
        moment."""
        async with database.session() as session:
            alert = await session.get(Alert, alert_id)
            if alert is None:
                return None
            channel_id, msg_id = alert.channel_id, alert.msg_id
            evidence = await tg.alert_evidence(
                session,
                channel_id=channel_id,
                msg_id=msg_id,
                window=timedelta(0),
            )
            top = await load_post_comments(
                session, channel_id=channel_id, msg_id=msg_id
            )
        if evidence is None or top is None or not top.comments:
            return None
        return render_tg_top_comments(
            top,
            channel_title=evidence.channel_title,
            channel_username=evidence.channel_username,
            msg_id=msg_id,
        )

    async def buttoned(
        self, session: AsyncSession, due: DuePost, *, at: datetime
    ) -> None:
        await mark_post_button(session, due.alert_id, at=at)

    async def sent_directly_since(
        self,
        session: AsyncSession,
        destination: Destination,
        *,
        since: datetime,
    ) -> int:
        return await tg.count_delivered_since(
            session, since=since, delivery=AlertDelivery.DIRECT
        )

    async def settle(self, session: AsyncSession, *, at: datetime) -> None:
        await tg.settle_folds(session, at=at)

    async def render(
        self,
        database: Database,
        alert: tg.PendingAlert,
        destination: Destination,
        *,
        now: datetime,
    ) -> str | None:
        """Dispatched on the kind, because a kind is exactly a claim about
        what the message should say — the alternative is one wording that
        fits a cascade and describes a view spike as three sources
        reposting."""
        window = timedelta(hours=settings.alert_cascade_window_hours)
        spike = alert.kind is not AlertKind.REPOST_CASCADE
        async with database.session() as session:
            evidence = await tg.alert_evidence(
                session,
                channel_id=alert.channel_id,
                msg_id=alert.msg_id,
                window=window,
            )
            folded = await tg.folded_posts(session, head=alert) if spike else 0
        if evidence is None:
            return None

        if spike:
            return render_spike(
                kind=alert.kind,
                channel_title=evidence.channel_title,
                channel_username=evidence.channel_username,
                msg_id=alert.msg_id,
                published_at=evidence.published_at,
                now=now,
                z=alert.value,
                text=evidence.text,
                folded=folded,
                observed=alert.observed,
                expected=alert.expected,
            )

        return render_cascade(
            channel_title=evidence.channel_title,
            channel_username=evidence.channel_username,
            msg_id=alert.msg_id,
            published_at=evidence.published_at,
            now=now,
            families=int(alert.value),
            carriers=[
                Carrier(title=title, username=username)
                for title, username in evidence.carriers
            ],
            text=evidence.text,
        )

    async def summary_entries(
        self,
        database: Database,
        destination: Destination,
        *,
        start: datetime,
        end: datetime,
    ) -> list[SummaryLine]:
        lines: list[SummaryLine] = []
        async with database.session() as session:
            alerts = await tg.delivered_between(session, start=start, end=end)
            for alert in alerts:
                # No carriers to read: a cascade's summary entry keeps
                # its families and loses its carrier list.
                evidence = await tg.alert_evidence(
                    session,
                    channel_id=alert.channel_id,
                    msg_id=alert.msg_id,
                    window=timedelta(0),
                )
                if evidence is None:
                    continue
                lines.append(
                    SummaryLine(
                        published_at=evidence.published_at,
                        raised_at=alert.raised_at,
                        alert_id=alert.id,
                        text=render_tg_summary_entry(
                            kind=alert.kind,
                            z=alert.value,
                            observed=alert.observed,
                            expected=alert.expected,
                            channel_title=evidence.channel_title,
                            channel_username=evidence.channel_username,
                            msg_id=alert.msg_id,
                            published_at=evidence.published_at,
                            zone=destination.zone,
                        ),
                    )
                )
        return _as_a_timeline(lines)


def _route(destination: Destination) -> YtAlertRoute:
    if destination.route is None:  # pragma: no cover - built that way
        raise ValueError(f"{destination.key} is not a YouTube topic")
    return destination.route


def _as_a_timeline(lines: list[SummaryLine]) -> list[SummaryLine]:
    """A day's entries as the reader re-reads the day: by publication
    time, not by when the alerts were sent, with ``raised_at`` and then
    the id breaking ties so a post's spike precedes its cascade
    deterministically."""
    return sorted(
        lines,
        key=lambda line: (line.published_at, line.raised_at, line.alert_id),
    )


class YoutubeQueue(Queue[yt.YtPendingAlert, DueVideo]):
    """``yt_alerts``: a destination per language that has a topic.

    An alert belongs to a topic by its channel's language as labelled when
    it is sent, so a claim is per route, and what no route takes is
    excluded before anything is claimed. What a message shows of the
    video — its title, its summary where one is stored, the chapter list
    of its description where it lists one — is read from storage as the
    message is rendered, in one session, and never kept on the alert.
    The top-comments button is put under the message its alert was sent
    to, as delivery recorded it, and so is a summary of its video that
    was stored after the alert went.
    """

    platform = Platform.YOUTUBE

    async def exclude(self, session: AsyncSession, *, at: datetime) -> int:
        return await yt.exclude_unroutable(session, at=at)

    async def claim(
        self,
        session: AsyncSession,
        destination: Destination,
        *,
        held: bool,
        limit: int | None,
    ) -> Sequence[yt.YtPendingAlert]:
        return await yt.claim(
            session, _route(destination), held=held, limit=limit
        )

    async def hold(
        self, session: AsyncSession, ids: Sequence[int], *, at: datetime
    ) -> None:
        await yt.hold(session, ids, at=at)

    async def delivered(
        self,
        session: AsyncSession,
        ids: Sequence[int],
        destination: Destination,
        *,
        delivery: Delivery,
        at: datetime,
        message_id: int,
    ) -> None:
        await yt.mark_delivered(
            session,
            ids,
            route=_route(destination),
            delivery=YtAlertDelivery(delivery),
            at=at,
            message_id=message_id,
        )

    async def failed(
        self, session: AsyncSession, ids: Sequence[int], *, error: str
    ) -> None:
        await yt.mark_failed(session, ids, error=error)

    async def buttons(
        self, session: AsyncSession, destination: Destination, *, limit: int
    ) -> Sequence[DueVideo]:
        return await due_videos(
            session, route=_route(destination), limit=limit
        )

    async def top_comments(
        self, database: Database, alert_id: int
    ) -> str | None:
        """The top comments of the alert's video as the loader works them
        out now, the video and its channel named as an alert names them.
        The alert's reading is named only because the evidence is read
        beside it."""
        async with database.session() as session:
            alert = await session.get(YtAlert, alert_id)
            if alert is None:
                return None
            video_id, scored_at = alert.video_id, alert.scored_at
            top = await load_video_comments(session, video_id=video_id)
            evidence = await yt.video_evidence(
                session, video_id=video_id, scored_at=scored_at
            )
        if evidence is None or top is None or not top.threads:
            return None
        return render_yt_top_comments(
            top,
            title=evidence.title,
            channel_title=evidence.channel_title,
            video_id=video_id,
        )

    async def buttoned(
        self, session: AsyncSession, due: DueVideo, *, at: datetime
    ) -> None:
        await mark_video_button(session, due.alert_id, at=at)

    async def summaries(
        self, database: Database, destination: Destination, *, limit: int
    ) -> Sequence[SummaryEdit]:
        """Each alert of the topic due one, drawn as it would have read
        with the summary: its message rendered again at the moment of its
        delivery, so that only the summary's lines differ from what was
        sent — the age of the video is the age it was told at. The
        chapter list is the one the description holds at this moment: one
        listed since the message went is drawn with the summary, and one
        taken away since is gone."""
        async with database.session() as session:
            due = await yt.summaries_due(
                session, _route(destination), limit=limit
            )
        return [
            SummaryEdit(
                alert_id=alert.id,
                message_id=alert.message_id,
                text=await self.render(
                    database, alert, destination, now=alert.delivered_at
                ),
            )
            for alert in due
        ]

    async def summary_written(
        self, session: AsyncSession, alert_id: int, *, at: datetime
    ) -> None:
        await yt.mark_summary_added(session, alert_id, at=at)

    async def sent_directly_since(
        self,
        session: AsyncSession,
        destination: Destination,
        *,
        since: datetime,
    ) -> int:
        return await yt.count_direct_since(
            session, _route(destination), since=since
        )

    async def settle(self, session: AsyncSession, *, at: datetime) -> None:
        await yt.settle_folds(session, at=at)

    async def render(
        self,
        database: Database,
        alert: yt.YtPendingAlert,
        destination: Destination,
        *,
        now: datetime,
        heading: str | None = None,
        russian: bool = False,
    ) -> str | None:
        """The video's evidence, its stored summary and the chapters its
        description lists, read in one session: the message describes a
        single moment, the summary of the video included — where one is
        stored when it is rendered, and the list as the description
        holds it then. ``heading`` opens it, as a radar alert's does.

        The summary is quoted in Russian where a Russian text is stored
        beside it, and in English otherwise, for the Russian topic — by
        its route — and wherever ``russian`` is given, as a radar
        message's destination has no route. The English topic quotes the
        English summary.
        """
        async with database.session() as session:
            evidence = await yt.yt_alert_evidence(session, alert)
            folded = await yt.folded_videos(session, head=alert)
            summary = await yt.summary_text(
                session,
                video_id=alert.video_id,
                russian=russian or destination.route is YtAlertRoute.RU,
            )
        if evidence is None:
            return None
        return render_youtube(
            kind=alert.kind,
            video_id=alert.video_id,
            title=evidence.title,
            channel_title=evidence.channel_title,
            started_at=evidence.started_at,
            z=alert.value,
            now=now,
            summary=summary,
            observed=(
                evidence.scored.comments
                if alert.kind is YtAlertKind.COMMENT_SPIKE
                else None
            ),
            expected=alert.expected,
            folded=folded,
            chapters=evidence.chapters,
            heading=heading,
        )

    async def summary_entries(
        self,
        database: Database,
        destination: Destination,
        *,
        start: datetime,
        end: datetime,
    ) -> list[SummaryLine]:
        lines: list[SummaryLine] = []
        async with database.session() as session:
            alerts = await yt.delivered_between(
                session, _route(destination), start=start, end=end
            )
            for alert in alerts:
                evidence = await yt.yt_alert_evidence(session, alert)
                if evidence is None:
                    continue
                lines.append(
                    SummaryLine(
                        published_at=evidence.started_at or alert.raised_at,
                        raised_at=alert.raised_at,
                        alert_id=alert.id,
                        text=render_yt_summary_entry(
                            kind=alert.kind,
                            z=alert.value,
                            observed=(
                                evidence.scored.comments
                                if alert.kind is YtAlertKind.COMMENT_SPIKE
                                else None
                            ),
                            expected=alert.expected,
                            title=evidence.title,
                            channel_title=evidence.channel_title,
                            started_at=evidence.started_at,
                            video_id=alert.video_id,
                            zone=destination.zone,
                        ),
                    )
                )
        return _as_a_timeline(lines)
