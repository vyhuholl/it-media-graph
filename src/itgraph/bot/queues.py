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
from itgraph.db.followups import (
    DuePost,
    DueVideo,
    due_posts,
    due_videos,
    mark_post_answered,
    mark_video_answered,
)
from itgraph.db.models import (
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
    "Followup",
    "Pending",
    "Queue",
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


class Followup(Protocol):
    """What the pass needs to know of a post or video due an answer with
    its top comments, whichever queue."""

    @property
    def alert_id(self) -> int: ...

    @property
    def message_id(self) -> int: ...


class Queue[P: Pending, F: Followup](ABC):
    """One platform's alerts, as delivery sees them, and the answers their
    posts or videos are due once their comments are read."""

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
    async def followups(
        self, session: AsyncSession, destination: Destination, *, limit: int
    ) -> Sequence[F]:
        """This destination's posts or videos due an answer with their top
        comments, the reading that has waited longest first."""

    @abstractmethod
    async def top_comments(self, database: Database, due: F) -> str | None:
        """The message that answers the alert with the top comments of its
        post or video, or ``None`` where nothing is left to show."""

    @abstractmethod
    async def answered(
        self, session: AsyncSession, due: F, *, at: datetime
    ) -> None:
        """Record that the alert was answered."""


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

    async def followups(
        self, session: AsyncSession, destination: Destination, *, limit: int
    ) -> Sequence[DuePost]:
        return await due_posts(session, limit=limit)

    async def top_comments(
        self, database: Database, due: DuePost
    ) -> str | None:
        """The post's top comments as the loader works them out now, the
        channel named as an alert names it. The evidence is read in the
        same session as the top, so the two describe one moment."""
        async with database.session() as session:
            evidence = await tg.alert_evidence(
                session,
                channel_id=due.channel_id,
                msg_id=due.msg_id,
                window=timedelta(0),
            )
            top = await load_post_comments(
                session, channel_id=due.channel_id, msg_id=due.msg_id
            )
        if evidence is None or top is None or not top.comments:
            return None
        return render_tg_top_comments(
            top,
            channel_title=evidence.channel_title,
            channel_username=evidence.channel_username,
            msg_id=due.msg_id,
        )

    async def answered(
        self, session: AsyncSession, due: DuePost, *, at: datetime
    ) -> None:
        await mark_post_answered(session, due.alert_id, at=at)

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
    excluded before anything is claimed. An answer with a video's top
    comments goes to the topic its alert was sent to, as delivery
    recorded it.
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

    async def followups(
        self, session: AsyncSession, destination: Destination, *, limit: int
    ) -> Sequence[DueVideo]:
        return await due_videos(
            session, route=_route(destination), limit=limit
        )

    async def top_comments(
        self, database: Database, due: DueVideo
    ) -> str | None:
        """The video's top comments as the loader works them out now, the
        video and its channel named as an alert names them. The alert's
        reading is named only because the evidence is read beside it."""
        async with database.session() as session:
            alert = await session.get(YtAlert, due.alert_id)
            top = await load_video_comments(session, video_id=due.video_id)
            evidence = (
                None
                if alert is None
                else await yt.video_evidence(
                    session, video_id=due.video_id, scored_at=alert.scored_at
                )
            )
        if evidence is None or top is None or not top.threads:
            return None
        return render_yt_top_comments(
            top,
            title=evidence.title,
            channel_title=evidence.channel_title,
            video_id=due.video_id,
        )

    async def answered(
        self, session: AsyncSession, due: DueVideo, *, at: datetime
    ) -> None:
        await mark_video_answered(session, due.alert_id, at=at)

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
    ) -> str | None:
        """The video's evidence and its stored summary, read in one
        session: the message describes a single moment, the summary of
        the video included — where one is stored when it is rendered."""
        async with database.session() as session:
            evidence = await yt.yt_alert_evidence(session, alert)
            folded = await yt.folded_videos(session, head=alert)
            summary = await yt.summary_text(session, video_id=alert.video_id)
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
