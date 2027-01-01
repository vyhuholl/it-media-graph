"""Public-corpus search helpers for MCP tools.

Reuses the repository's existing word-probe expressions (``embed.words``),
block-reading helpers (``embed.search``), and scoring/RRF fusion
(``embed.rank``), parameterized for a single target filter set instead of
the bot's 18 interactive filter buckets.

Every path enforces the public ``seed`` boundary:
- Telegram: ``status = 'seed'``, ``kind IS DISTINCT FROM 'vacancies'``,
  ``username IS NOT NULL``, and trimmed post text ``>= MIN_POST`` (10).
- YouTube: ``status = 'seed'``.
"""

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

import numpy as np
from numpy.typing import NDArray
from sqlalchemy import select, text, tuple_
from sqlalchemy.ext.asyncio import AsyncSession

from itgraph.db.models import (
    POST_WORDS,
    SUMMARY_WORDS,
    TRACK_WORDS,
    VIDEO_WORDS,
    ChannelKind,
    ChannelStatus,
    MessageMetric,
    YtRawVideoStat,
)
from itgraph.embed.model import MODEL_KEY, EmbeddingModel
from itgraph.embed.radar import decode
from itgraph.embed.rank import (
    FUSE,
    HUNDRED,
    MIN_POST,
    _Best,
    _best_per_video,
    _fuse,
    _scored_block,
)
from itgraph.embed.search import (
    _CHUNKS,
    _POSTS,
    _SUMMARIES,
    _SUMMARIES_RU,
    _VIDEOS,
    BLOCK,
    TELEGRAM,
    YOUTUBE,
    Candidate,
    Lang,
    Source,
    blocks,
    lines,
)
from itgraph.embed.words import COMMON, lexemes
from itgraph.mcp.refs import ChannelRef, DateWindow

__all__ = [
    "SearchFilterSpec",
    "SearchItem",
    "has_search_term",
    "hybrid_search",
    "keyword_search",
    "reactions_total",
    "similar_search",
]

_MAX_EXCERPT = 300
# Where a hit with no known publication moment sorts among the others: as
# the oldest, so a dated one stands before it.
_OLDEST = datetime.min.replace(tzinfo=UTC)


@dataclass(frozen=True, slots=True)
class SearchFilterSpec:
    """Single target filter set applied before results are selected."""

    source: Source = Source.ALL
    lang: Lang = Lang.ALL
    window: DateWindow = field(
        default_factory=lambda: DateWindow(since=None, until=None)
    )
    kind: str | None = None
    channel: ChannelRef | None = None
    limit: int = 10


@dataclass(frozen=True, slots=True)
class SearchItem:
    """Compact search or similarity hit returned to MCP clients.

    ``metrics`` is the latest stored reading of the item, under the keys
    ``get_item`` gives it, so a client judging a hit by its engagement
    reads it where the hit is listed; ``None`` where none was read.
    ``duration`` is a video's ISO 8601 length: a hit found through one
    fragment of a long video's subtitles says less about the video than
    its score says about the fragment, and the length is what tells a
    client to read around ``at_sec`` before judging.
    """

    ref: str
    platform: str
    channel: str
    channel_ref: str
    published_at: str | None
    link: str
    title: str | None
    excerpt: str
    at_sec: int | None = None
    match_source: str = "meaning"
    score: float | None = None
    metrics: dict[str, Any] | None = None
    duration: str | None = None
    # The query's words the item matched, in the query's order, where it
    # matched any: a keyword score is their summed weight and says nothing
    # of which of them an item holds.
    matched_words: Sequence[str] | None = None

    def as_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "ref": self.ref,
            "platform": self.platform,
            "channel": self.channel,
            "channel_ref": self.channel_ref,
            "published_at": self.published_at,
            "link": self.link,
            "excerpt": self.excerpt,
            "match_source": self.match_source,
            "metrics": self.metrics,
        }
        if self.title is not None:
            payload["title"] = self.title
        if self.at_sec is not None:
            payload["at_sec"] = self.at_sec
        if self.score is not None:
            payload["score"] = round(self.score, 4)
        if self.duration is not None:
            payload["duration"] = self.duration
        if self.matched_words:
            payload["matched_words"] = list(self.matched_words)
        return payload


def reactions_total(reactions: Any) -> int | None:
    """The reactions of one reading summed over their kinds; none if absent."""
    if not isinstance(reactions, dict):
        return None
    total = 0
    for val in reactions.values():
        if isinstance(val, (int, float)):
            total += int(val)
    return total


def has_search_term(query: str) -> bool:
    """Accept queries holding at least 2 alphanumeric chars (1 word ok)."""
    cleaned = query.strip()
    return sum(1 for ch in cleaned if ch.isalnum()) >= 2


def _parse_clock_seconds(at: str | None) -> int | None:
    if not at:
        return None
    parts = [int(p) for p in at.split(":")]
    if len(parts) == 2:
        return parts[0] * 60 + parts[1]
    if len(parts) == 3:
        return parts[0] * 3600 + parts[1] * 60 + parts[2]
    return None


async def _eligible_tg_channels(
    session: AsyncSession, spec: SearchFilterSpec
) -> dict[int, tuple[str | None, str | None]]:
    """Public non-vacancy seed TG channels matching ``spec``."""
    if not spec.source.telegram:
        return {}
    if spec.channel is not None and spec.channel.platform != "tg":
        return {}
    clauses = [
        f"status = '{ChannelStatus.SEED.value}'",
        f"kind IS DISTINCT FROM '{ChannelKind.VACANCIES.value}'",
        "username IS NOT NULL",
    ]
    params: dict[str, Any] = {}
    if spec.lang is not Lang.ALL:
        clauses.append("lang::text = :lang")
        params["lang"] = spec.lang.value
    if spec.kind is not None:
        clauses.append("kind::text = :kind")
        params["kind"] = spec.kind
    if spec.channel is not None:
        if spec.channel.channel_id is not None:
            clauses.append("tg_id = :tg_id")
            params["tg_id"] = spec.channel.channel_id
        elif spec.channel.username is not None:
            clauses.append("lower(username) = :username")
            params["username"] = spec.channel.username
    rows = await session.execute(
        text(
            f"SELECT tg_id, username, title FROM tg_channels "
            f"WHERE {' AND '.join(clauses)}"
        ),
        params,
    )
    return {row.tg_id: (row.username, row.title) for row in rows}


async def _eligible_yt_channels(
    session: AsyncSession, spec: SearchFilterSpec
) -> dict[str, str]:
    """Seed YT channels matching ``spec`` (``channel_id -> display title``)."""
    if not spec.source.youtube:
        return {}
    if spec.channel is not None and spec.channel.platform != "yt":
        return {}
    clauses = [f"c.status = '{ChannelStatus.SEED.value}'"]
    params: dict[str, Any] = {}
    if spec.lang is not Lang.ALL:
        clauses.append("c.lang::text = :lang")
        params["lang"] = spec.lang.value
    if spec.kind is not None:
        clauses.append("c.kind::text = :kind")
        params["kind"] = spec.kind
    if spec.channel is not None:
        if spec.channel.yt_channel_id is not None:
            clauses.append("c.channel_id = :channel_id")
            params["channel_id"] = spec.channel.yt_channel_id
        elif spec.channel.yt_handle is not None:
            clauses.append(
                "lower(ltrim(COALESCE(rc.payload #>> '{snippet,customUrl}', ''), '@')) = :handle"
            )
            params["handle"] = spec.channel.yt_handle
    rows = await session.execute(
        text(
            f"""
            SELECT c.channel_id,
                   COALESCE(rc.payload #>> '{{snippet,title}}', c.channel_id) AS title
              FROM yt_channels c
              LEFT JOIN yt_raw_channels rc ON rc.channel_id = c.channel_id
             WHERE {" AND ".join(clauses)}
            """
        ),
        params,
    )
    return {row.channel_id: str(row.title) for row in rows}


async def _eligible_post_meta(
    session: AsyncSession,
    channel_ids: Sequence[int],
    window: DateWindow,
    *,
    model_key: str,
    require_embedding: bool,
) -> dict[tuple[int, int], datetime | None]:
    if not channel_ids:
        return {}
    bounds = [
        "m.channel_id = ANY(:channels)",
        f"length(btrim(m.payload ->> 'message')) >= {MIN_POST}",
    ]
    params: dict[str, Any] = {"channels": list(channel_ids)}
    if window.since is not None:
        bounds.append("(m.payload ->> 'date')::timestamptz >= :since")
        params["since"] = window.since
    if window.until is not None:
        bounds.append("(m.payload ->> 'date')::timestamptz < :until")
        params["until"] = window.until
    if require_embedding:
        bounds.append("e.model_key = :model_key")
        params["model_key"] = model_key
        sql = (
            "SELECT m.channel_id, m.msg_id, "
            "(m.payload ->> 'date')::timestamptz AS moment "
            "FROM tg_post_embeddings e "
            "JOIN tg_raw_messages m "
            "ON m.channel_id = e.channel_id AND m.msg_id = e.msg_id "
            f"WHERE {' AND '.join(bounds)}"
        )
    else:
        sql = (
            "SELECT m.channel_id, m.msg_id, "
            "(m.payload ->> 'date')::timestamptz AS moment "
            "FROM tg_raw_messages m "
            f"WHERE {' AND '.join(bounds)}"
        )
    rows = await session.execute(text(sql), params)
    return {(row.channel_id, row.msg_id): row.moment for row in rows}


async def _eligible_videos(
    session: AsyncSession,
    channel_ids: Sequence[str],
    window: DateWindow,
) -> set[str]:
    if not channel_ids:
        return set()
    bounds = ["v.channel_id = ANY(:channels)"]
    params: dict[str, Any] = {"channels": list(channel_ids)}
    if window.since is not None:
        bounds.append(
            "(v.payload #>> '{snippet,publishedAt}')::timestamptz >= :since"
        )
        params["since"] = window.since
    if window.until is not None:
        bounds.append(
            "(v.payload #>> '{snippet,publishedAt}')::timestamptz < :until"
        )
        params["until"] = window.until
    rows = await session.execute(
        text(
            f"SELECT v.video_id FROM yt_raw_videos v "
            f"WHERE {' AND '.join(bounds)}"
        ),
        params,
    )
    return {str(row[0]) for row in rows}


@dataclass(frozen=True, slots=True)
class _WordHit:
    """What one item matched of the query's words, and what that weighs.

    ``moment`` is when the item was published: items that matched the
    same words weigh the same, and between those the newer stands first,
    where before them the order was whatever the dictionary held.
    """

    count: int
    weight: float
    moment: datetime | None
    # A video's text the first match was found in: title, summary, subtitle.
    source: str = ""
    words: tuple[str, ...] = ()


async def _keyword_candidates(
    session: AsyncSession,
    words: Sequence[str],
    *,
    tg_channels: Sequence[int],
    yt_channels: Sequence[str],
    window: DateWindow,
) -> tuple[dict[tuple[int, int], _WordHit], dict[str, _WordHit]]:
    """Full-text keyword hits over raw texts with filters applied in SQL.

    Uses the existing GIN expressions directly (works even for posts or
    videos without embeddings). Returns, per item, how many of ``words``
    it matched and what they weigh together, when it was published and
    which words those were, in the query's order; for a video also the
    kind of its text (``title``/``summary``/``subtitle``) first matched.
    """
    if not words:
        return {}, {}

    post_hits: dict[tuple[int, int], set[str]] = {}
    post_weights: dict[str, float] = {}
    video_hits: dict[str, set[str]] = {}
    video_weights: dict[str, float] = {}
    video_source: dict[str, str] = {}
    moments: dict[tuple[int, int] | str, datetime | None] = {}

    date_tg = ""
    date_yt = ""
    base_params: dict[str, Any] = {}
    if window.since is not None:
        date_tg += (
            " AND (tg_raw_messages.payload ->> 'date')::timestamptz >= :since"
        )
        date_yt += " AND (yt_raw_videos.payload #>> '{snippet,publishedAt}')::timestamptz >= :since"
        base_params["since"] = window.since
    if window.until is not None:
        date_tg += (
            " AND (tg_raw_messages.payload ->> 'date')::timestamptz < :until"
        )
        date_yt += " AND (yt_raw_videos.payload #>> '{snippet,publishedAt}')::timestamptz < :until"
        base_params["until"] = window.until

    # Estimate population sizes for IDF bounds.
    post_pop = 0
    if tg_channels:
        post_pop = int(
            await session.scalar(
                text(
                    "SELECT count(*) FROM tg_raw_messages "
                    "WHERE channel_id = ANY(:channels)"
                ),
                {"channels": list(tg_channels)},
            )
            or 0
        )
    yt_pop = 0
    if yt_channels:
        yt_pop = int(
            await session.scalar(
                text(
                    "SELECT count(*) FROM yt_raw_videos "
                    "WHERE channel_id = ANY(:channels)"
                ),
                {"channels": list(yt_channels)},
            )
            or 0
        )

    post_bound = max(post_pop // COMMON + 1, 50)
    yt_bound = max(yt_pop // COMMON + 1, 50)

    for word in words:
        if tg_channels:
            rows = (
                await session.execute(
                    text(
                        f"""
                        SELECT tg_raw_messages.channel_id, tg_raw_messages.msg_id,
                               (tg_raw_messages.payload ->> 'date')::timestamptz AS moment
                          FROM tg_raw_messages
                         WHERE tg_raw_messages.channel_id = ANY(:channels)
                           AND length(btrim(tg_raw_messages.payload ->> 'message')) >= {MIN_POST}
                           AND {POST_WORDS} @@ CAST(:lexeme AS tsquery)
                           {date_tg}
                         LIMIT :limit
                        """
                    ),
                    {
                        **base_params,
                        "channels": list(tg_channels),
                        "lexeme": word,
                        "limit": post_bound + 1,
                    },
                )
            ).all()
            if rows and len(rows) <= post_bound:
                post_weights[word] = math.log(1 + max(post_pop, 1) / len(rows))
                for channel_id, msg_id, moment in rows:
                    post_hits.setdefault((channel_id, msg_id), set()).add(word)
                    moments[(channel_id, msg_id)] = moment

        if yt_channels:
            probes = (
                (
                    "title",
                    f"""
                    SELECT yt_raw_videos.video_id,
                           (yt_raw_videos.payload #>> '{{snippet,publishedAt}}')::timestamptz AS moment
                      FROM yt_raw_videos
                     WHERE yt_raw_videos.channel_id = ANY(:channels)
                       AND {VIDEO_WORDS} @@ CAST(:lexeme AS tsquery)
                       {date_yt}
                     LIMIT :limit
                    """,
                ),
                (
                    "summary",
                    f"""
                    SELECT yt_video_summaries.video_id,
                           (yt_raw_videos.payload #>> '{{snippet,publishedAt}}')::timestamptz AS moment
                      FROM yt_video_summaries
                      JOIN yt_raw_videos ON yt_raw_videos.video_id = yt_video_summaries.video_id
                     WHERE yt_raw_videos.channel_id = ANY(:channels)
                       AND {SUMMARY_WORDS} @@ CAST(:lexeme AS tsquery)
                       {date_yt}
                     LIMIT :limit
                    """,
                ),
                (
                    "subtitle",
                    f"""
                    SELECT yt_raw_subtitles.video_id,
                           (yt_raw_videos.payload #>> '{{snippet,publishedAt}}')::timestamptz AS moment
                      FROM yt_raw_subtitles
                      JOIN yt_raw_videos ON yt_raw_videos.video_id = yt_raw_subtitles.video_id
                     WHERE yt_raw_videos.channel_id = ANY(:channels)
                       AND {TRACK_WORDS} @@ CAST(:lexeme AS tsquery)
                       {date_yt}
                     LIMIT :limit
                    """,
                ),
            )
            for label, sql in probes:
                rows = (
                    await session.execute(
                        text(sql),
                        {
                            **base_params,
                            "channels": list(yt_channels),
                            "lexeme": word,
                            "limit": yt_bound + 1,
                        },
                    )
                ).all()
                if rows and len(rows) <= yt_bound:
                    weight = math.log(1 + max(yt_pop, 1) / len(rows))
                    video_weights[word] = max(
                        video_weights.get(word, 0.0), weight
                    )
                    for vid, moment in rows:
                        vid_str = str(vid)
                        video_hits.setdefault(vid_str, set()).add(word)
                        video_source.setdefault(vid_str, label)
                        moments[vid_str] = moment

    def ordered(held: set[str]) -> tuple[str, ...]:
        return tuple(word for word in words if word in held)

    scored_posts = {
        key: _WordHit(
            count=len(held),
            weight=sum(post_weights[w] for w in held),
            moment=moments.get(key),
            words=ordered(held),
        )
        for key, held in post_hits.items()
    }
    scored_videos = {
        vid: _WordHit(
            count=len(held),
            weight=sum(video_weights[w] for w in held),
            moment=moments.get(vid),
            source=video_source[vid],
            words=ordered(held),
        )
        for vid, held in video_hits.items()
    }
    return scored_posts, scored_videos


async def _latest_metrics(
    session: AsyncSession,
    posts: Sequence[tuple[int, int]],
    videos: Sequence[str],
) -> tuple[dict[tuple[int, int], dict[str, Any]], dict[str, dict[str, Any]]]:
    """The latest stored reading of each hit, under ``get_item``'s keys.

    One read a platform for the whole list: without it a client judging
    hits by their engagement called ``get_item`` once per hit, and met
    the per-minute limit on the way.
    """
    post_metrics: dict[tuple[int, int], dict[str, Any]] = {}
    if posts:
        rows = await session.execute(
            select(
                MessageMetric.channel_id,
                MessageMetric.msg_id,
                MessageMetric.observed_at,
                MessageMetric.views,
                MessageMetric.forwards,
                MessageMetric.reactions,
                MessageMetric.comments,
            )
            .where(
                tuple_(MessageMetric.channel_id, MessageMetric.msg_id).in_(
                    posts
                )
            )
            # Oldest first, so the last row read of a post is its latest.
            .order_by(MessageMetric.observed_at)
        )
        for (
            cid,
            mid,
            observed_at,
            views,
            forwards,
            reactions,
            comments,
        ) in rows:
            post_metrics[(int(cid), int(mid))] = {
                "observed_at": observed_at.isoformat(),
                "views": views,
                "forwards": forwards,
                "reactions_total": reactions_total(reactions),
                "comments": comments,
            }
    video_metrics: dict[str, dict[str, Any]] = {}
    if videos:
        rows = await session.execute(
            select(
                YtRawVideoStat.video_id,
                YtRawVideoStat.observed_at,
                YtRawVideoStat.views,
                YtRawVideoStat.likes,
                YtRawVideoStat.comments,
            )
            .where(YtRawVideoStat.video_id.in_(videos))
            .order_by(YtRawVideoStat.observed_at)
        )
        for vid, observed_at, views, likes, comments in rows:
            video_metrics[str(vid)] = {
                "observed_at": observed_at.isoformat(),
                "views": views,
                "likes": likes,
                "comments": comments,
            }
    return post_metrics, video_metrics


async def _hydrate_items(
    session: AsyncSession,
    ranked: Sequence[tuple[Candidate, str]],
    tg_channels: dict[int, tuple[str | None, str | None]],
    matched: Mapping[tuple[Any, ...], Sequence[str]] | None = None,
) -> list[SearchItem]:
    """The hits of a ranking, read back with their texts, metrics and words.

    ``matched`` names, by the candidate's key, the query's words an item
    matched, where it matched any.
    """
    if not ranked:
        return []
    matched = matched or {}
    candidates = [cand for cand, _ in ranked]
    hit_map = await lines(session, candidates)
    post_keys = [
        (int(cand.key[0]), int(cand.key[1]))
        for cand, _ in ranked
        if cand.platform == TELEGRAM and cand.key in hit_map
    ]
    vid_ids = sorted(
        {
            str(cand.key[0])
            for cand, _ in ranked
            if cand.platform == YOUTUBE and cand.key in hit_map
        }
    )
    post_metrics, video_metrics = await _latest_metrics(
        session, post_keys, vid_ids
    )
    yt_channels_of: dict[str, tuple[str, str | None]] = {}
    if vid_ids:
        rows = await session.execute(
            text(
                "SELECT video_id, channel_id, "
                "payload #>> '{contentDetails,duration}' AS duration "
                "FROM yt_raw_videos "
                "WHERE video_id = ANY(:vids)"
            ),
            {"vids": vid_ids},
        )
        yt_channels_of = {
            str(r.video_id): (str(r.channel_id), r.duration) for r in rows
        }

    items: list[SearchItem] = []
    for cand, match_source in ranked:
        hit = hit_map.get(cand.key)
        if hit is None:
            continue
        if cand.platform == TELEGRAM:
            cid, mid = int(cand.key[0]), int(cand.key[1])
            username, _ = tg_channels.get(cid, (None, None))
            ch_ref = f"@{username}" if username else f"tg:{cid}"
            items.append(
                SearchItem(
                    ref=f"tg:{cid}:{mid}",
                    platform="tg",
                    channel=hit.channel,
                    channel_ref=ch_ref,
                    published_at=(
                        hit.published_at.isoformat()
                        if hit.published_at is not None
                        else hit.date or None
                    ),
                    link=hit.link,
                    title=None,
                    excerpt=hit.excerpt[:_MAX_EXCERPT],
                    match_source=match_source,
                    score=cand.score,
                    metrics=post_metrics.get((cid, mid)),
                    matched_words=matched.get(cand.key),
                )
            )
        else:
            vid = str(cand.key[0])
            yt_cid, duration = yt_channels_of.get(vid, ("", None))
            items.append(
                SearchItem(
                    ref=f"yt:{vid}",
                    platform="yt",
                    channel=hit.channel,
                    channel_ref=f"yt:{yt_cid}" if yt_cid else hit.channel,
                    published_at=(
                        hit.published_at.isoformat()
                        if hit.published_at is not None
                        else hit.date or None
                    ),
                    link=hit.link,
                    title=hit.title,
                    excerpt=hit.excerpt[:_MAX_EXCERPT],
                    at_sec=_parse_clock_seconds(hit.at),
                    match_source=match_source,
                    score=cand.score,
                    metrics=video_metrics.get(vid),
                    duration=duration,
                    matched_words=matched.get(cand.key),
                )
            )
    return items


async def keyword_search(
    session: AsyncSession,
    *,
    query: str,
    spec: SearchFilterSpec,
) -> list[SearchItem]:
    """PostgreSQL full-text search with zero embedding model usage."""
    if not has_search_term(query):
        raise ValueError(
            "query must contain at least 2 alphanumeric characters"
        )
    tg_channels = await _eligible_tg_channels(session, spec)
    yt_channels = await _eligible_yt_channels(session, spec)
    if not tg_channels and not yt_channels:
        return []
    words = await lexemes(session, query)
    if not words:
        return []
    post_hits, video_hits = await _keyword_candidates(
        session,
        words,
        tg_channels=list(tg_channels),
        yt_channels=list(yt_channels),
        window=spec.window,
    )
    ranked: list[tuple[tuple[int, float, datetime, str], Candidate, str]] = []
    for (cid, mid), hit in post_hits.items():
        ranked.append(
            (
                # The most words matched, then the rarest, then the newest;
                # the reference last, so equal hits keep one order.
                (hit.count, hit.weight, hit.moment or _OLDEST, f"{cid}:{mid}"),
                Candidate(hit.weight, TELEGRAM, (cid, mid)),
                "keyword",
            )
        )
    for vid, hit in video_hits.items():
        ranked.append(
            (
                (hit.count, hit.weight, hit.moment or _OLDEST, vid),
                Candidate(hit.weight, YOUTUBE, (vid,)),
                f"keyword:{hit.source}",
            )
        )
    ranked.sort(key=lambda item: item[0], reverse=True)
    top = [(cand, src) for _, cand, src in ranked[: spec.limit]]
    matched = {key: hit.words for key, hit in post_hits.items()} | {
        (vid,): hit.words for vid, hit in video_hits.items()
    }
    return await _hydrate_items(session, top, tg_channels, matched)


async def _rank_vector(
    session: AsyncSession,
    query_vec: NDArray[np.float32],
    *,
    spec: SearchFilterSpec,
    query_words: Sequence[str],
    exclude_tg: tuple[int, int] | None,
    exclude_yt: str | None,
    model_key: str,
    block: int,
) -> list[SearchItem]:
    tg_channels = await _eligible_tg_channels(session, spec)
    yt_channels = await _eligible_yt_channels(session, spec)
    if not tg_channels and not yt_channels:
        return []

    posts_meta = await _eligible_post_meta(
        session,
        list(tg_channels),
        spec.window,
        model_key=model_key,
        require_embedding=True,
    )
    videos_allowed = await _eligible_videos(
        session, list(yt_channels), spec.window
    )
    if exclude_yt is not None:
        videos_allowed.discard(exclude_yt)
    if exclude_tg is not None:
        posts_meta.pop(exclude_tg, None)

    depth = max(HUNDRED, spec.limit) if query_words else spec.limit
    kw_posts: dict[tuple[int, int], _WordHit] = {}
    kw_videos: dict[str, _WordHit] = {}
    if query_words:
        kw_posts, kw_videos = await _keyword_candidates(
            session,
            query_words,
            tg_channels=list(tg_channels),
            yt_channels=list(yt_channels),
            window=spec.window,
        )

    post_scores_for_kw: dict[tuple[int, int], float] = {}
    post_best = _Best(depth)
    if posts_meta:
        async for rows in blocks(
            session,
            _POSTS,
            model_key,
            block=block,
            channels=list(tg_channels),
        ):
            scores = _scored_block(rows, query_vec)
            for idx, row in enumerate(rows):
                key = (int(row[0]), int(row[1]))
                if key not in posts_meta:
                    continue
                score = float(scores[idx])
                if key in kw_posts:
                    post_scores_for_kw[key] = score
                if score > post_best.weakest:
                    post_best.offer(score, key)

    yt_scores_for_kw: dict[str, float] = {}
    video_best_cand: dict[str, tuple[float, tuple[Any, ...], str]] = {}

    def record_yt(
        vid: str, score: float, key: tuple[Any, ...], label: str
    ) -> None:
        if vid not in videos_allowed:
            return
        if vid in kw_videos:
            yt_scores_for_kw[vid] = max(
                yt_scores_for_kw.get(vid, -math.inf), score
            )
        current = video_best_cand.get(vid)
        if current is None or score > current[0]:
            video_best_cand[vid] = (score, key, label)

    if videos_allowed:
        # Chunks streamed per block, keeping each video's best chunk.
        carried: tuple[str, float, int] | None = None
        async for rows in blocks(session, _CHUNKS, model_key, block=block):
            bests = _best_per_video(rows, _scored_block(rows, query_vec))
            if carried is not None:
                if bests[0][0] == carried[0]:
                    if carried[1] > bests[0][1]:
                        bests[0] = carried
                else:
                    record_yt(
                        carried[0],
                        carried[1],
                        (carried[0], carried[2]),
                        "subtitle",
                    )
            carried = bests.pop()
            for vid, score, chunk_no in bests:
                record_yt(vid, score, (vid, chunk_no), "subtitle")
        if carried is not None:
            record_yt(
                carried[0], carried[1], (carried[0], carried[2]), "subtitle"
            )

        for kind, label in (
            (_VIDEOS, "title"),
            (_SUMMARIES, "summary"),
            (_SUMMARIES_RU, "summary_ru"),
        ):
            async for rows in blocks(session, kind, model_key, block=block):
                scores = _scored_block(rows, query_vec)
                for idx, row in enumerate(rows):
                    vid = str(row[0])
                    record_yt(vid, float(scores[idx]), (vid,), label)

    post_meaning = [
        (int(key[0]), int(key[1])) for _, key in post_best.ranked()
    ]
    post_kw_order = [
        key
        for key, _ in sorted(
            (
                (k, (v.count, v.weight, post_scores_for_kw[k]))
                for k, v in kw_posts.items()
                if k in post_scores_for_kw and k in posts_meta
            ),
            key=lambda item: item[1],
            reverse=True,
        )[:HUNDRED]
    ]
    post_fused = (
        _fuse(post_meaning, post_kw_order)
        if post_kw_order
        else {k: 1 / (FUSE + i) for i, k in enumerate(post_meaning, 1)}
    )
    post_scores = {
        (int(k[0]), int(k[1])): s for s, k in post_best.ranked()
    } | post_scores_for_kw

    video_meaning_keys = [
        (vid,)
        for vid, _ in sorted(
            video_best_cand.items(),
            key=lambda item: item[1][0],
            reverse=True,
        )[:depth]
    ]
    video_kw_order = [
        (vid,)
        for vid, _ in sorted(
            (
                (v, (meta.count, meta.weight, yt_scores_for_kw[v]))
                for v, meta in kw_videos.items()
                if v in yt_scores_for_kw and v in videos_allowed
            ),
            key=lambda item: item[1],
            reverse=True,
        )[:HUNDRED]
    ]
    video_fused = (
        _fuse(video_meaning_keys, video_kw_order)
        if video_kw_order
        else {k: 1 / (FUSE + i) for i, k in enumerate(video_meaning_keys, 1)}
    )

    use_fused = bool(post_kw_order or video_kw_order)
    merged: list[tuple[float, Candidate, str]] = []
    for pkey, score_fuse in post_fused.items():
        cos = post_scores.get(pkey, 0.0)
        rank_val = score_fuse if use_fused else cos
        src = "hybrid" if pkey in kw_posts else "meaning"
        merged.append((rank_val, Candidate(cos, TELEGRAM, pkey), src))
    for vkey, score_fuse in video_fused.items():
        vid = str(vkey[0])
        if vid not in video_best_cand:
            continue
        cos, cand_key, label = video_best_cand[vid]
        rank_val = score_fuse if use_fused else cos
        src = f"hybrid:{label}" if vid in kw_videos else label
        merged.append((rank_val, Candidate(cos, YOUTUBE, cand_key), src))

    merged.sort(key=lambda item: item[0], reverse=True)
    top = [(cand, src) for _, cand, src in merged[: spec.limit]]
    matched = {key: hit.words for key, hit in kw_posts.items()} | {
        (vid,): hit.words for vid, hit in kw_videos.items()
    }
    return await _hydrate_items(session, top, tg_channels, matched)


async def hybrid_search(
    session: AsyncSession,
    model: EmbeddingModel,
    *,
    query: str,
    spec: SearchFilterSpec,
    model_key: str = MODEL_KEY,
    block: int = BLOCK,
) -> list[SearchItem]:
    """Hybrid meaning+words search over eligible public seed texts."""
    if not has_search_term(query):
        raise ValueError(
            "query must contain at least 2 alphanumeric characters"
        )
    query_vec = decode(model.embed_query(query))
    words = await lexemes(session, query)
    return await _rank_vector(
        session,
        query_vec,
        spec=spec,
        query_words=words,
        exclude_tg=None,
        exclude_yt=None,
        model_key=model_key,
        block=block,
    )


async def similar_search(
    session: AsyncSession,
    *,
    target_vector: NDArray[np.float32],
    exclude_tg: tuple[int, int] | None,
    exclude_yt: str | None,
    spec: SearchFilterSpec,
    model_key: str = MODEL_KEY,
    block: int = BLOCK,
) -> list[SearchItem]:
    """Vector similarity against a stored vector (no model run)."""
    return await _rank_vector(
        session,
        target_vector,
        spec=spec,
        query_words=(),
        exclude_tg=exclude_tg,
        exclude_yt=exclude_yt,
        model_key=model_key,
        block=block,
    )
