"""The topic radar's tables: candidates, their verdicts and the copies
sent to subscribers.

The writing is split between three callers. The scoring pass records a
candidate in the transaction that writes its alert, and queues the video for
urgent enrichment with it. The radar pass reads what is ready, what it is
compared with, records a verdict and makes a copy for each started
subscriber. The bot writes what became of each copy, and a subscriber's
choice to turn the hot topics off, which closes their unsent copies as a
block does.

Nothing here reads a chat id: a subscriber is a hash, and the bot finds the
chat by hashing its own list.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import (
    DateTime,
    and_,
    cast,
    exists,
    func,
    literal,
    or_,
    select,
    update,
)
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from itgraph.db.bot_subscriptions import radar_eligible_filter
from itgraph.db.models import (
    BotSubscriber,
    Channel,
    ChannelKind,
    ChannelStatus,
    RawMessage,
    TgChannelLang,
    TgPostEmbedding,
    YtAlert,
    YtAlertKind,
    YtChannel,
    YtCommentRead,
    YtLang,
    YtRadarBasis,
    YtRadarCandidate,
    YtRadarDelivery,
    YtRadarDeliveryOutcome,
    YtRadarVerdict,
    YtRawCommentThread,
    YtRawVideo,
    YtUrgentVideo,
    YtVideoEmbedding,
    YtVideoFormat,
)
from itgraph.db.tg_channels import families_subquery
from itgraph.db.yt_subtitles import SECONDS, enqueue_urgent
from itgraph.db.yt_summaries import stored_summary_vectors, summary_stored

__all__ = [
    "ButtonCopy",
    "ClaimedCopy",
    "ReadyCandidate",
    "ReplayAlert",
    "VideoVectors",
    "WindowPost",
    "button_copies",
    "claim_copies",
    "make_copies",
    "mark_button",
    "mark_copy_failed",
    "mark_copy_sent",
    "passed_videos_unread",
    "ready_candidates",
    "record_candidates",
    "record_verdict",
    "replay_alerts",
    "russian_channels",
    "start_subscriber",
    "stop_subscriber",
    "turn_hot_topics_off",
    "turn_hot_topics_on",
    "video_vectors",
    "window_posts",
]

# A Telegram post's publication moment, as the collector stored it.
PUBLISHED = cast(RawMessage.payload["date"].astext, DateTime(timezone=True))


async def record_candidates(
    session: AsyncSession,
    rows: Sequence[tuple[int, YtAlertKind, str]],
    *,
    channels: Mapping[str, str],
    formats: Mapping[str, YtVideoFormat],
    languages: Mapping[str, YtLang],
    at: datetime,
) -> int:
    """Make a radar candidate of each long English video among raised alerts.

    ``rows`` are the alerts a pass wrote, as ``raise_yt_spikes`` returns
    them: their id, kind and video, heads and folds alike. A video is a
    candidate once, naming the first alert of it in this pass; a later pass's
    alert for one already recorded adds nothing and queues nothing. The
    video is put in the urgent enrichment queue in the same transaction, so
    the hourly passes read it out of turn.

    ``channels`` names each video's channel, ``formats`` its format as the
    pass worked it out, and ``languages`` each channel's label. Only a
    long-form video of a channel labelled ``en`` is a candidate: a short is
    not the topic radar's, and a Russian or unlabelled channel's is what the
    Russian side already is.

    Returns how many candidates were recorded.
    """
    wanted = [
        (alert_id, video)
        for alert_id, _kind, video in rows
        if formats.get(video) is YtVideoFormat.LONG
        and languages.get(channels.get(video, "")) is YtLang.EN
    ]
    if not wanted:
        return 0

    recorded = await session.execute(
        insert(YtRadarCandidate)
        .values(
            [
                {"video_id": video, "alert_id": alert_id}
                for alert_id, video in wanted
            ]
        )
        .on_conflict_do_nothing(index_elements=[YtRadarCandidate.video_id])
        .returning(YtRadarCandidate.video_id)
    )
    videos = [row[0] for row in recorded]
    for video in videos:
        await enqueue_urgent(session, video_id=video, at=at)
    return len(videos)


@dataclass(frozen=True, slots=True)
class ReadyCandidate:
    """A candidate that can be judged now.

    ``has_summary`` says a summary of its video is stored under its
    searchable track and the configured model: judged by the blend where it
    is, by the title alone where it is not. ``raised_at`` is its alert's
    moment, which a replay's window ends at.
    """

    video_id: str
    alert_id: int
    raised_at: datetime
    has_summary: bool


async def ready_candidates(
    session: AsyncSession, *, now: datetime, max_age: timedelta
) -> list[ReadyCandidate]:
    """Every unjudged candidate whose video can be judged, oldest first.

    One statement, so that what is ready cannot change between deciding it
    and reading it. A candidate is ready when a summary of its video is
    stored, or its video has left the urgent queue, or its alert is
    ``max_age`` old. A candidate still queued and younger waits.
    """
    queued = exists(
        select(1).where(YtUrgentVideo.video_id == YtRadarCandidate.video_id)
    )
    has_summary = summary_stored(YtRadarCandidate.video_id)
    rows = await session.execute(
        select(
            YtRadarCandidate.video_id,
            YtRadarCandidate.alert_id,
            YtAlert.raised_at,
            has_summary.label("has_summary"),
        )
        .join(YtAlert, YtAlert.id == YtRadarCandidate.alert_id)
        .where(
            YtRadarCandidate.verdict.is_(None),
            or_(
                has_summary,
                ~queued,
                YtAlert.raised_at <= now - max_age,
            ),
        )
        .order_by(YtAlert.raised_at, YtRadarCandidate.video_id)
    )
    return [
        ReadyCandidate(
            video_id=video,
            alert_id=alert,
            raised_at=raised_at,
            has_summary=bool(summary),
        )
        for video, alert, raised_at, summary in rows.tuples()
    ]


async def russian_channels(session: AsyncSession) -> list[int]:
    """Seed channels that are not vacancy feeds and labelled ``ru``.

    The language is the channel record's, worked out from its stored
    texts by ``label_channels`` at the start of each embedding job, and
    is not counted here. A channel with no stored text has none, and so
    is not among them.
    """
    rows = await session.execute(
        select(Channel.tg_id)
        .where(
            Channel.status == ChannelStatus.SEED,
            Channel.kind.is_distinct_from(ChannelKind.VACANCIES),
            Channel.lang == TgChannelLang.RU,
        )
        .order_by(Channel.tg_id)
    )
    return list(rows.scalars())


@dataclass(frozen=True, slots=True)
class WindowPost:
    """One Telegram post of the comparison window."""

    channel_id: int
    msg_id: int
    family: int
    published: datetime
    username: str | None
    body: str
    vec: bytes


async def window_posts(
    session: AsyncSession,
    *,
    channel_ids: Sequence[int],
    since: datetime,
    until: datetime,
    model_key: str,
) -> list[WindowPost]:
    """The posts of those channels in the window, with their families.

    A post is one with a stored text and a vector of the configured model.
    Its family is the channel's where it has one, and the channel itself
    otherwise, which is how independent coverage is counted.
    """
    if not channel_ids:
        return []
    families = families_subquery()
    rows = await session.execute(
        select(
            RawMessage.channel_id,
            RawMessage.msg_id,
            func.coalesce(families.c.family_key, RawMessage.channel_id),
            PUBLISHED,
            Channel.username,
            RawMessage.payload["message"].astext,
            TgPostEmbedding.vec,
        )
        .join(
            TgPostEmbedding,
            and_(
                TgPostEmbedding.channel_id == RawMessage.channel_id,
                TgPostEmbedding.msg_id == RawMessage.msg_id,
                TgPostEmbedding.model_key == model_key,
            ),
        )
        .join(Channel, Channel.tg_id == RawMessage.channel_id)
        .outerjoin(families, families.c.channel_id == RawMessage.channel_id)
        .where(
            RawMessage.channel_id.in_(channel_ids),
            PUBLISHED >= since,
            PUBLISHED < until,
            func.coalesce(RawMessage.payload["message"].astext, "") != "",
        )
        .order_by(PUBLISHED, RawMessage.channel_id, RawMessage.msg_id)
    )
    return [
        WindowPost(
            channel_id=channel,
            msg_id=msg,
            family=family,
            published=published,
            username=username,
            body=body,
            vec=vec,
        )
        for channel, msg, family, published, username, body, vec in rows.tuples()
    ]


@dataclass(frozen=True, slots=True)
class VideoVectors:
    """A video's stored vectors, either possibly absent."""

    title: bytes | None
    summary: bytes | None


async def video_vectors(
    session: AsyncSession, *, video_ids: Sequence[str], model_key: str
) -> dict[str, VideoVectors]:
    """Those videos' title-with-description and summary vectors.

    Only vectors of the configured model: another model's are not in its
    space. The summary is the one about the video's searchable track, the
    same rule that decides whether it was stored.
    """
    if not video_ids:
        return {}
    titles = {
        video: vec
        for video, vec in (
            await session.execute(
                select(YtVideoEmbedding.video_id, YtVideoEmbedding.vec).where(
                    YtVideoEmbedding.video_id.in_(video_ids),
                    YtVideoEmbedding.model_key == model_key,
                )
            )
        ).tuples()
    }
    summaries = await stored_summary_vectors(
        session, video_ids=video_ids, model_key=model_key
    )
    return {
        video: VideoVectors(
            title=titles.get(video), summary=summaries.get(video)
        )
        for video in video_ids
    }


async def record_verdict(
    session: AsyncSession,
    *,
    video_id: str,
    at: datetime,
    basis: YtRadarBasis,
    similarity: float,
    families: int,
    verdict: YtRadarVerdict,
) -> bool:
    """Record a candidate's judgement, once.

    False where a verdict is already recorded: a candidate is judged once
    and never revised, and a later run's second opinion is dropped rather
    than written over the first.
    """
    result = await session.execute(
        update(YtRadarCandidate)
        .where(
            YtRadarCandidate.video_id == video_id,
            YtRadarCandidate.verdict.is_(None),
        )
        .values(
            checked_at=at,
            basis=basis,
            similarity=similarity,
            families=families,
            verdict=verdict,
        )
        .returning(YtRadarCandidate.video_id)
    )
    return result.first() is not None


async def make_copies(
    session: AsyncSession, *, video_id: str, passed_at: datetime
) -> int:
    """One copy of a passed alert for each active, started subscriber.

    Unstarted, blocked, revoked, and expired subscribers get none, and one
    already holding a copy of the video keeps it: a second pass adds
    nothing. Returns how many copies were made.
    """
    made = await session.execute(
        insert(YtRadarDelivery)
        .from_select(
            ["video_id", "subscriber", "passed_at"],
            select(
                literal(video_id, type_=YtRadarDelivery.video_id.type),
                BotSubscriber.subscriber,
                literal(passed_at, type_=YtRadarDelivery.passed_at.type),
            ).where(radar_eligible_filter(passed_at)),
        )
        .on_conflict_do_nothing(
            index_elements=[
                YtRadarDelivery.video_id,
                YtRadarDelivery.subscriber,
            ]
        )
        .returning(YtRadarDelivery.subscriber)
    )
    return len(list(made))


@dataclass(frozen=True, slots=True)
class ReplayAlert:
    """One long English video's first alert of the period, as a replay
    judges it: what the video says, and when the alert was raised."""

    video_id: str
    alert_id: int
    raised_at: datetime
    title: str
    description: str


async def replay_alerts(
    session: AsyncSession,
    *,
    since: datetime,
    until: datetime,
    short_max_seconds: int,
) -> list[ReplayAlert]:
    """The first alert of each long English video raised in the period.

    Taken from the alerts themselves rather than the candidates table, so a
    replay runs on the data that exists before the first candidate was
    recorded. A video's first alert is the one its candidate would have
    named.
    """
    first = (
        select(
            YtAlert.id.label("alert_id"),
            YtAlert.video_id.label("video_id"),
            YtAlert.raised_at.label("raised_at"),
        )
        .distinct(YtAlert.video_id)
        .order_by(YtAlert.video_id, YtAlert.raised_at, YtAlert.id)
        .subquery("first")
    )
    rows = await session.execute(
        select(
            first.c.video_id,
            first.c.alert_id,
            first.c.raised_at,
            YtRawVideo.payload["snippet"]["title"].astext,
            func.coalesce(
                YtRawVideo.payload["snippet"]["description"].astext, ""
            ),
        )
        .join(YtRawVideo, YtRawVideo.video_id == first.c.video_id)
        .join(YtChannel, YtChannel.channel_id == YtRawVideo.channel_id)
        .where(
            first.c.raised_at >= since,
            first.c.raised_at < until,
            YtChannel.lang == YtLang.EN,
            SECONDS > short_max_seconds,
        )
        .order_by(first.c.raised_at, first.c.video_id)
    )
    return [
        ReplayAlert(
            video_id=video,
            alert_id=alert,
            raised_at=raised_at,
            title=title,
            description=description,
        )
        for video, alert, raised_at, title, description in rows.tuples()
    ]


async def passed_videos_unread(
    session: AsyncSession, *, limit: int | None = None
) -> list[str]:
    """The passed candidates whose video has no reading of its comments.

    Any stored reading counts as read, whether the urgent one, a scheduled
    age's or one taken by hand, so a video read for another reason is not
    asked for again. Oldest check first.
    """
    rows = await session.execute(
        select(YtRadarCandidate.video_id)
        .outerjoin(
            YtCommentRead,
            YtCommentRead.video_id == YtRadarCandidate.video_id,
        )
        .where(
            YtRadarCandidate.verdict == YtRadarVerdict.PASSED,
            YtCommentRead.video_id.is_(None),
        )
        .order_by(YtRadarCandidate.checked_at, YtRadarCandidate.video_id)
        .limit(limit)
    )
    return list(rows.scalars())


@dataclass(frozen=True, slots=True)
class ClaimedCopy:
    """One subscriber's copy the bot has claimed to send.

    ``alert_id`` is the trigger alert's, for the message and its button;
    ``attempts`` is how often it failed before.
    """

    video_id: str
    subscriber: str
    alert_id: int
    attempts: int
    passed_at: datetime


async def claim_copies(
    session: AsyncSession,
    *,
    subscribers: Sequence[str],
    limit: int,
    now: datetime,
) -> list[ClaimedCopy]:
    """Up to ``limit`` outstanding copies of active, started subscribers.

    Oldest first, and each row locked while the caller holds the
    transaction, so a second claimer skips what this one has taken. A copy
    already sent, or closed unsent, is not outstanding.
    """
    rows = await session.execute(
        select(
            YtRadarDelivery.video_id,
            YtRadarDelivery.subscriber,
            YtRadarCandidate.alert_id,
            YtRadarDelivery.attempts,
            YtRadarDelivery.passed_at,
        )
        .join(
            YtRadarCandidate,
            YtRadarCandidate.video_id == YtRadarDelivery.video_id,
        )
        .join(
            BotSubscriber,
            BotSubscriber.subscriber == YtRadarDelivery.subscriber,
        )
        .where(
            YtRadarDelivery.delivered_at.is_(None),
            YtRadarDelivery.subscriber.in_(subscribers),
            radar_eligible_filter(now),
        )
        .order_by(
            YtRadarDelivery.passed_at,
            YtRadarDelivery.video_id,
            YtRadarDelivery.subscriber,
        )
        .limit(limit)
        .with_for_update(skip_locked=True, of=YtRadarDelivery)
    )
    return [
        ClaimedCopy(
            video_id=video,
            subscriber=subscriber,
            alert_id=alert,
            attempts=attempts,
            passed_at=passed,
        )
        for video, subscriber, alert, attempts, passed in rows.tuples()
    ]


async def mark_copy_sent(
    session: AsyncSession,
    *,
    video_id: str,
    subscriber: str,
    at: datetime,
    message_id: int,
) -> None:
    """Record that a message carried the copy, and where it is."""
    await session.execute(
        update(YtRadarDelivery)
        .where(
            YtRadarDelivery.video_id == video_id,
            YtRadarDelivery.subscriber == subscriber,
        )
        .values(
            delivered_at=at,
            outcome=YtRadarDeliveryOutcome.DIRECT,
            message_id=message_id,
            last_error=None,
        )
    )


async def mark_copy_failed(
    session: AsyncSession,
    *,
    video_id: str,
    subscriber: str,
    error: str,
) -> None:
    """Count one failed send; the copy stays outstanding for a later pass."""
    await session.execute(
        update(YtRadarDelivery)
        .where(
            YtRadarDelivery.video_id == video_id,
            YtRadarDelivery.subscriber == subscriber,
        )
        .values(attempts=YtRadarDelivery.attempts + 1, last_error=error[:2000])
    )


async def _close_unsent_copies(
    session: AsyncSession, *, subscriber: str, at: datetime
) -> int:
    """Close a subscriber's unsent copies; returns how many there were."""
    closed = await session.execute(
        update(YtRadarDelivery)
        .where(
            YtRadarDelivery.subscriber == subscriber,
            YtRadarDelivery.delivered_at.is_(None),
        )
        .values(delivered_at=at, outcome=YtRadarDeliveryOutcome.CLOSED)
        .returning(YtRadarDelivery.video_id)
    )
    return len(closed.all())


async def stop_subscriber(
    session: AsyncSession, *, subscriber: str, at: datetime
) -> int:
    """Stop a subscription and close its unsent copies.

    Returns how many copies were closed. A closed copy counts in neither
    series and is sent to nobody until the subscriber starts again; copies
    already sent keep their messages and are not touched.
    """
    await session.execute(
        update(BotSubscriber)
        .where(BotSubscriber.subscriber == subscriber)
        .values(stopped_at=at)
    )
    return await _close_unsent_copies(session, subscriber=subscriber, at=at)


async def turn_hot_topics_off(
    session: AsyncSession, *, subscriber: str, at: datetime
) -> int:
    """A subscriber turns the hot-topic alerts off.

    Records the choice and closes their unsent copies, as a block does,
    but writes ``hot_topics_off_at`` alone: the subscription stays
    active, its last-day and expiry notices keep coming, and the admin
    does not read a block. Returns how many copies were closed.
    """
    await session.execute(
        update(BotSubscriber)
        .where(BotSubscriber.subscriber == subscriber)
        .values(hot_topics_off_at=at)
    )
    return await _close_unsent_copies(session, subscriber=subscriber, at=at)


async def turn_hot_topics_on(
    session: AsyncSession, *, subscriber: str, at: datetime
) -> int:
    """A subscriber turns the hot-topic alerts back on.

    Clears the choice. A copy still unsent is closed first: it was made
    while they were off — by a pass on an older image, or one whose
    reading predates their press — and is not a video that passed since
    they turned the alerts on. Only what passes from now on reaches them.
    Returns how many copies were closed.
    """
    closed = await _close_unsent_copies(session, subscriber=subscriber, at=at)
    await session.execute(
        update(BotSubscriber)
        .where(BotSubscriber.subscriber == subscriber)
        .values(hot_topics_off_at=None)
    )
    return closed


async def start_subscriber(
    session: AsyncSession,
    *,
    subscriber: str,
    at: datetime,
    chat_id: int | None = None,
) -> None:
    """Start a subscription, or restart it after a block.

    When ``chat_id`` is omitted, updates an existing active row without
    creating a hash-only row lacking ``chat_id``.
    """
    if chat_id is None:
        await session.execute(
            update(BotSubscriber)
            .where(BotSubscriber.subscriber == subscriber)
            .values(started_at=at, stopped_at=None)
        )
        return
    await session.execute(
        insert(BotSubscriber)
        .values(
            subscriber=subscriber,
            chat_id=chat_id,
            added_at=at,
            started_at=at,
            stopped_at=None,
        )
        .on_conflict_do_update(
            index_elements=[BotSubscriber.subscriber],
            set_={"chat_id": chat_id, "started_at": at, "stopped_at": None},
        )
    )


@dataclass(frozen=True, slots=True)
class ButtonCopy:
    """A sent copy whose message is due the top-comments button."""

    video_id: str
    subscriber: str
    alert_id: int
    message_id: int


async def button_copies(
    session: AsyncSession, *, subscribers: Sequence[str], limit: int
) -> list[ButtonCopy]:
    """Sent copies with a message, no button yet, and comments stored.

    The reading may have been taken before the message or after it; any
    stored thread is what the button would show. Oldest delivery first.
    """
    threads = exists(
        select(1).where(
            YtRawCommentThread.video_id == YtRadarDelivery.video_id
        )
    )
    rows = await session.execute(
        select(
            YtRadarDelivery.video_id,
            YtRadarDelivery.subscriber,
            YtRadarCandidate.alert_id,
            YtRadarDelivery.message_id,
        )
        .join(
            YtRadarCandidate,
            YtRadarCandidate.video_id == YtRadarDelivery.video_id,
        )
        .where(
            YtRadarDelivery.subscriber.in_(subscribers),
            YtRadarDelivery.delivered_at.is_not(None),
            YtRadarDelivery.outcome == YtRadarDeliveryOutcome.DIRECT,
            YtRadarDelivery.comments_button_at.is_(None),
            YtRadarDelivery.message_id.is_not(None),
            threads,
        )
        .order_by(YtRadarDelivery.delivered_at, YtRadarDelivery.video_id)
        .limit(limit)
        .with_for_update(skip_locked=True, of=YtRadarDelivery)
    )
    return [
        ButtonCopy(
            video_id=video,
            subscriber=subscriber,
            alert_id=alert,
            message_id=message,
        )
        for video, subscriber, alert, message in rows.tuples()
        if message is not None
    ]


async def mark_button(
    session: AsyncSession, *, video_id: str, subscriber: str, at: datetime
) -> None:
    """Record that the copy's message was answered for its button.

    Written whether the button went on or the message was gone: either way
    it is not asked for again.
    """
    await session.execute(
        update(YtRadarDelivery)
        .where(
            YtRadarDelivery.video_id == video_id,
            YtRadarDelivery.subscriber == subscriber,
        )
        .values(comments_button_at=at)
    )
