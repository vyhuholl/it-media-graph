"""The topic radar's pass: judge what is ready, and copy a passed alert
to each subscriber.

What is ready, what it is compared with and what is recorded are the
database's (`db/yt_radar.py`); the likeness is arithmetic
(`embed/radar.py`). This module is the order of the work: nothing ready is
nothing done and no model loaded; otherwise the window's missing vectors
are made first, then each candidate's own, then one matrix for all of them,
then a verdict and its copies in one transaction a candidate.

The model is loaded by the caller, as the embedding command loads it.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta

import numpy as np
from numpy.typing import NDArray

from itgraph.db.embed import embed_recent_posts, embed_video
from itgraph.db.models import YtRadarBasis, YtRadarVerdict
from itgraph.db.session import Database
from itgraph.db.yt_radar import (
    ReadyCandidate,
    ReplayAlert,
    VideoVectors,
    WindowPost,
    make_copies,
    passed_videos_unread,
    ready_candidates,
    record_verdict,
    replay_alerts,
    russian_channels,
    video_vectors,
    window_posts,
)
from itgraph.db.yt_summaries import stored_summary_texts
from itgraph.embed.model import MODEL_KEY, EmbeddingModel
from itgraph.embed.radar import blend, close, cosines, decode
from itgraph.embed.search import post_link
from itgraph.yt.comments import fetch_video_comments

__all__ = [
    "CommentsSummary",
    "RadarSummary",
    "Replay",
    "ReplayJudgement",
    "replay_radar",
    "run_radar",
    "run_radar_comments",
]

# The summary's share of the blend: measured with the thresholds.
SUMMARY_WEIGHT = 0.7


@dataclass(frozen=True, slots=True)
class RadarSummary:
    """What one radar run judged and sent."""

    now: datetime
    judged: int = 0
    passed: int = 0
    covered: int = 0
    copies: int = 0

    def line(self) -> str:
        return (
            f"radar judged {self.judged} candidates: {self.passed} passed, "
            f"{self.covered} covered, {self.copies} copies made"
        )


@dataclass(frozen=True, slots=True)
class Judged:
    """One candidate's judgement, before it is written."""

    candidate: ReadyCandidate
    basis: YtRadarBasis
    similarity: float
    families: int
    verdict: YtRadarVerdict


def _matrix(posts: Sequence[WindowPost]) -> NDArray[np.float32]:
    """The window's vectors, one row a post; no posts is an empty matrix."""
    if not posts:
        return np.empty((0, 0), dtype=np.float32)
    return np.stack([decode(post.vec) for post in posts])


def _stored(
    vectors: dict[str, VideoVectors], video: str, which: str
) -> NDArray[np.float32] | None:
    """One of a video's stored vectors, decoded, where it was stored."""
    row = vectors.get(video)
    blob = getattr(row, which) if row is not None else None
    return decode(blob) if blob is not None else None


def judge(
    candidate: ReadyCandidate,
    *,
    title: NDArray[np.float32] | None,
    summary: NDArray[np.float32] | None,
    posts: Sequence[WindowPost],
    matrix: NDArray[np.float32],
    threshold: float,
    fallback_threshold: float,
    max_families: int,
) -> Judged:
    """How one candidate reads against the window.

    The blend where a summary vector is stored, the title alone otherwise,
    under that basis's threshold. The families are the distinct ones among
    the close posts, and the verdict passes while at most ``max_families``
    of them covered the topic.
    """
    basis = YtRadarBasis.SUMMARY if summary is not None else YtRadarBasis.TITLE
    if title is None and summary is None:
        # Nothing to compare: no text of the video was stored, so no post
        # can be close to it.
        return Judged(candidate, basis, 0.0, 0, YtRadarVerdict.PASSED)
    query = (
        blend(summary, title, SUMMARY_WEIGHT)
        if summary is not None and title is not None
        else (summary if summary is not None else title)
    )
    assert query is not None
    limit = threshold if basis is YtRadarBasis.SUMMARY else fallback_threshold
    if len(posts) == 0:
        likeness = np.empty(0, dtype=np.float32)
    else:
        likeness = cosines(query, matrix)
    near = close(likeness, limit)
    families = len({posts[int(i)].family for i in np.flatnonzero(near)})
    return Judged(
        candidate,
        basis,
        float(likeness.max()) if likeness.size else 0.0,
        families,
        YtRadarVerdict.PASSED
        if families <= max_families
        else YtRadarVerdict.COVERED,
    )


async def run_radar(
    database: Database,
    model: EmbeddingModel,
    *,
    now: datetime,
    window_days: int,
    max_families: int,
    threshold: float,
    fallback_threshold: float,
    max_age: timedelta,
    model_key: str = MODEL_KEY,
) -> RadarSummary:
    """Judge every candidate ready now, and copy what passed.

    Nothing ready ends the run before the model is used at all: no vector is
    made and nothing changes. Otherwise the window's missing vectors are made
    first, so no candidate is judged against a set the run is about to
    change, then each candidate's title and summary.
    """
    async with database.session() as session:
        ready = await ready_candidates(session, now=now, max_age=max_age)
        if not ready:
            return RadarSummary(now=now)
        channels = await russian_channels(session)

    since = now - timedelta(days=window_days)
    await embed_recent_posts(
        database,
        model,
        channel_ids=channels,
        since=since,
        model_key=model_key,
    )
    for candidate in ready:
        await embed_video(
            database,
            model,
            video_id=candidate.video_id,
            model_key=model_key,
            chunks=False,
        )

    async with database.session() as session:
        posts = await window_posts(
            session,
            channel_ids=channels,
            since=since,
            until=now,
            model_key=model_key,
        )
        vectors = await video_vectors(
            session,
            video_ids=[candidate.video_id for candidate in ready],
            model_key=model_key,
        )

    matrix = _matrix(posts)
    judged = [
        judge(
            candidate,
            title=_stored(vectors, candidate.video_id, "title"),
            summary=_stored(vectors, candidate.video_id, "summary"),
            posts=posts,
            matrix=matrix,
            threshold=threshold,
            fallback_threshold=fallback_threshold,
            max_families=max_families,
        )
        for candidate in ready
    ]

    copies = 0
    for entry in judged:
        async with database.session() as session:
            written = await record_verdict(
                session,
                video_id=entry.candidate.video_id,
                at=now,
                basis=entry.basis,
                similarity=entry.similarity,
                families=entry.families,
                verdict=entry.verdict,
            )
            if written and entry.verdict is YtRadarVerdict.PASSED:
                copies += await make_copies(
                    session, video_id=entry.candidate.video_id, passed_at=now
                )

    return RadarSummary(
        now=now,
        judged=len(judged),
        passed=sum(1 for e in judged if e.verdict is YtRadarVerdict.PASSED),
        covered=sum(1 for e in judged if e.verdict is YtRadarVerdict.COVERED),
        copies=copies,
    )


@dataclass(frozen=True, slots=True)
class ReplayJudgement:
    """One replayed alert: how it reads under every threshold asked.

    ``families`` and ``verdicts`` are keyed by threshold, because a family
    counts only once a post is close, and that is the threshold's doing.
    ``best`` is its most similar post of the window, if any.
    """

    alert: ReplayAlert
    basis: YtRadarBasis
    similarity: float
    best: WindowPost | None
    families: dict[float, int]
    verdicts: dict[float, YtRadarVerdict]


@dataclass(frozen=True, slots=True)
class Replay:
    """What a replay found, per threshold and candidate."""

    thresholds: tuple[float, ...]
    judgements: tuple[ReplayJudgement, ...]

    def counts(self, threshold: float) -> tuple[int, int]:
        """How many passed and how many were covered at one threshold."""
        verdicts = [entry.verdicts[threshold] for entry in self.judgements]
        passed = sum(1 for v in verdicts if v is YtRadarVerdict.PASSED)
        return passed, len(verdicts) - passed

    def lines(self) -> list[str]:
        """One line per threshold."""
        return [
            f"threshold {threshold:.2f}: "
            f"{self.counts(threshold)[0]} passed, "
            f"{self.counts(threshold)[1]} covered"
            for threshold in self.thresholds
        ]

    def listing(self) -> list[str]:
        """Each candidate's block: what it was judged by, and what it met."""
        lines: list[str] = []
        for entry in self.judgements:
            alert = entry.alert
            lines.append(
                f"{alert.video_id}  {entry.basis.value:<7} "
                f"best {entry.similarity:.3f}  raised "
                f"{alert.raised_at:%Y-%m-%d %H:%M}"
            )
            for threshold in self.thresholds:
                lines.append(
                    f"  at {threshold:.2f}: {entry.families[threshold]} "
                    f"families -> {entry.verdicts[threshold].value}"
                )
            if entry.best is not None:
                post = entry.best
                words = " ".join(post.body.split())[:60]
                lines.append(
                    f"  best post: @{post.username or post.channel_id} "
                    f"{post.published:%Y-%m-%d} «{words}» "
                    f"{post_link(post.channel_id, post.msg_id, post.username)}"
                )
        return lines


def _text(title: str, description: str) -> str:
    """A video's title with description, as the embedding job joins them."""
    return f"{title}\n\n{description}" if description else title


async def replay_radar(
    database: Database,
    model: EmbeddingModel,
    *,
    now: datetime,
    days: float,
    thresholds: Sequence[float],
    fallback_threshold: float,
    max_families: int,
    window_days: int,
    short_max_seconds: int,
    model_key: str = MODEL_KEY,
) -> Replay:
    """Judge the period's alerts as the pass would have, writing nothing.

    The alerts are the period's own, not the candidates table's, so it runs
    on data from before the first candidate. Each is judged with its window
    ending at its alert's raising, under every threshold given. A video's
    missing vector is made in memory and written nowhere; a post of the
    window with no stored vector is skipped.
    """
    async with database.session() as session:
        alerts = await replay_alerts(
            session,
            since=now - timedelta(days=days),
            until=now,
            short_max_seconds=short_max_seconds,
        )
        if not alerts:
            return Replay(tuple(thresholds), ())
        channels = await russian_channels(session)
        earliest = min(alert.raised_at for alert in alerts) - timedelta(
            days=window_days
        )
        posts = await window_posts(
            session,
            channel_ids=channels,
            since=earliest,
            until=now,
            model_key=model_key,
        )
        video_ids = [alert.video_id for alert in alerts]
        vectors = await video_vectors(
            session, video_ids=video_ids, model_key=model_key
        )
        summaries = await stored_summary_texts(session, video_ids=video_ids)

    matrix = _matrix(posts)

    def title_of(alert: ReplayAlert) -> NDArray[np.float32]:
        stored = vectors.get(alert.video_id)
        title_vec = stored.title if stored is not None else None
        if title_vec is not None:
            return decode(title_vec)
        made = model.embed_passages([_text(alert.title, alert.description)])[0]
        return decode(made)

    def summary_of(alert: ReplayAlert) -> NDArray[np.float32] | None:
        stored = vectors.get(alert.video_id)
        summary_vec = stored.summary if stored is not None else None
        if summary_vec is not None:
            return decode(summary_vec)
        text = summaries.get(alert.video_id)
        if text is None:
            return None
        return decode(model.embed_passages([text])[0])

    judged: list[ReplayJudgement] = []
    for alert in alerts:
        title = title_of(alert)
        summary = summary_of(alert)
        basis = (
            YtRadarBasis.SUMMARY if summary is not None else YtRadarBasis.TITLE
        )
        query = (
            blend(summary, title, SUMMARY_WEIGHT)
            if summary is not None
            else title
        )
        inside = [
            index
            for index, post in enumerate(posts)
            if alert.raised_at - timedelta(days=window_days)
            <= post.published
            < alert.raised_at
        ]
        if inside and matrix.size:
            likeness = cosines(query, matrix[inside])
        else:
            likeness = np.empty(0, dtype=np.float32)
        families: dict[float, int] = {}
        verdicts: dict[float, YtRadarVerdict] = {}
        for threshold in thresholds:
            limit = (
                threshold
                if basis is YtRadarBasis.SUMMARY
                else fallback_threshold
            )
            near = close(likeness, limit)
            counted = len(
                {posts[inside[i]].family for i in np.flatnonzero(near)}
            )
            families[threshold] = counted
            verdicts[threshold] = (
                YtRadarVerdict.PASSED
                if counted <= max_families
                else YtRadarVerdict.COVERED
            )
        best = (
            posts[inside[int(np.argmax(likeness))]] if likeness.size else None
        )
        judged.append(
            ReplayJudgement(
                alert=alert,
                basis=basis,
                similarity=float(likeness.max()) if likeness.size else 0.0,
                best=best,
                families=families,
                verdicts=verdicts,
            )
        )
    return Replay(tuple(thresholds), tuple(judged))


@dataclass(frozen=True, slots=True)
class CommentsSummary:
    """How many passed videos' comments one run read."""

    read: int

    def line(self) -> str:
        return f"read the comments of {self.read} passed videos"


async def run_radar_comments(
    database: Database, *, limit: int | None = None
) -> CommentsSummary:
    """Read the top comments of every passed video that has none yet.

    One unit a video, out of turn, as ``yt comments --fetch`` reads one: the
    reading is urgent, and a video with any stored reading is left alone. An
    error ends the run where it happens, and what was not read is selected
    by the next one.
    """
    async with database.session() as session:
        videos = await passed_videos_unread(session, limit=limit)
    for video in videos:
        await fetch_video_comments(database, video)
    return CommentsSummary(read=len(videos))
