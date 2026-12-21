"""The bot's ranking: the corpus by blocks, into every list a press can
ask for.

A query is ranked once, for every choice at a time: nine lists of
Telegram posts and nine of videos — three periods by three languages —
each keeping its best twenty. ``All`` sources merges the two lists of a
pair, which is exact: the best twenty of a union lie among the best
twenty of its parts. So a press under a results message is answered from
what one ranking holds, and the corpus is not read again for it.

What the bot's readers may open alone is ranked: the posts of seed
channels that have a username and are no vacancy feed — the others'
vectors are never read — and none under ten characters. The console's
search (``embed.search``) lists what it listed, untouched by all three.

The moments, languages and lengths the lists need are read once, before
the vectors; then each block of vectors is held, scored and dropped: the
model and one block in memory, against the console's whole matrix. Each
list remembers its weakest kept score, and once the lists are full most
rows are passed over by one comparison against the weakest of them.

``rank_against`` is ``🔎 Похожее``: the same reading with one list — every
period, language and source — against a vector a caller brings, with one
video left out.
"""

import enum
import heapq
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from itertools import count
from math import inf
from typing import TYPE_CHECKING, Any, NamedTuple

import numpy as np
from numpy.typing import NDArray
from sqlalchemy import text
from sqlalchemy.engine import Row
from sqlalchemy.ext.asyncio import AsyncSession

from itgraph.db.models import ChannelKind, ChannelStatus
from itgraph.embed.model import MODEL_KEY, EmbeddingModel
from itgraph.embed.radar import decode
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
    Hit,
    Lang,
    _scored,
    blocks,
    lines,
)

if TYPE_CHECKING:
    from itgraph.db.session import Database

__all__ = ["EVERY", "ONE", "Lists", "Period", "rank", "rank_against"]

# A Telegram post shorter than this, trimmed, is never a result, however
# close it ranks: a caption alone — «.», «?», «ок» — says nothing a
# reader can open.
MIN_POST = 10


class Period(enum.StrEnum):
    """How far back a list reaches, counted from the moment of the search:
    the last 7×24 hours, the last 30×24, or all time."""

    ALL = "all"
    DAYS_7 = "7"
    DAYS_30 = "30"

    @property
    def days(self) -> int | None:
        if self is Period.DAYS_7:
            return 7
        if self is Period.DAYS_30:
            return 30
        return None


type Key = tuple[Period, Lang]
type RowKey = tuple[Any, ...]

PERIODS: tuple[Period, ...] = (Period.ALL, Period.DAYS_7, Period.DAYS_30)
LANGUAGES: tuple[Lang, ...] = (Lang.ALL, Lang.RU, Lang.EN)
# Every list a results message's rows can ask for, and the one `🔎 Похожее`
# answers from.
EVERY: tuple[Key, ...] = tuple(
    (p, lang) for p in PERIODS for lang in LANGUAGES
)
ONE: tuple[Key, ...] = ((Period.ALL, Lang.ALL),)


@dataclass(frozen=True)
class Lists:
    """What one ranking holds: a list of posts and a list of videos for
    every period and language asked, each best first."""

    posts: dict[Key, tuple[Hit, ...]]
    videos: dict[Key, tuple[Hit, ...]]

    def merged(self, period: Period, lang: Lang) -> list[Hit]:
        """The two lists of a pair as one, best first — posts ahead at a
        tie, as the console's stable sort keeps them."""
        both = (*self.posts[period, lang], *self.videos[period, lang])
        return sorted(both, key=lambda hit: hit.score, reverse=True)


class _Post(NamedTuple):
    moment: int | None  # milliseconds since the epoch; none where unreadable
    length: int
    language: Lang | None


class _Video(NamedTuple):
    moment: int | None
    language: Lang | None


type _ChunkBest = tuple[str, float, int]  # video, score, chunk number


class _Best:
    """One list's best ``size`` rows, its weakest kept score at the root.

    A row is kept while the list has room, and after that only above the
    weakest: at a tie the row already in stays. Read order breaks a tie
    between two kept rows, so a list comes out as a stable sort of what
    was read would have it.
    """

    def __init__(self, size: int) -> None:
        self._size = size
        self._heap: list[tuple[float, int, RowKey]] = []
        self._read = count()

    @property
    def weakest(self) -> float:
        """The score a row has to be above to be kept; below everything
        while the list has room."""
        if len(self._heap) < self._size:
            return -inf
        return self._heap[0][0]

    def offer(self, score: float, key: RowKey) -> None:
        if len(self._heap) < self._size:
            heapq.heappush(self._heap, (score, next(self._read), key))
        elif score > self._heap[0][0]:
            heapq.heapreplace(self._heap, (score, next(self._read), key))

    def ranked(self) -> list[tuple[float, RowKey]]:
        """What is kept, best first, and read first at a tie."""
        return [
            (score, key)
            for score, _, key in sorted(
                self._heap, key=lambda kept: (-kept[0], kept[1])
            )
        ]


class _Narrow:
    """One kind's lists, one for every period and language asked."""

    def __init__(self, keys: Sequence[Key], top: int, now: datetime) -> None:
        self._lists = {key: _Best(top) for key in keys}
        self._sinces = {
            period: _since(now, period) for period in {p for p, _ in keys}
        }

    @property
    def floor(self) -> float:
        """Below the weakest score any of the lists still keeps: a row
        under it is kept by none, and is passed over by this comparison."""
        return min(best.weakest for best in self._lists.values())

    def offer(
        self,
        score: float,
        key: RowKey,
        moment: int | None,
        language: Lang | None,
    ) -> None:
        """Offer a row to every list it belongs to: those of its period,
        by the moment it was published, and of its language, by its
        channel's. A row with no moment belongs to all time alone."""
        for (period, lang), best in self._lists.items():
            since = self._sinces[period]
            if since is not None and (moment is None or moment < since):
                continue
            if lang is not Lang.ALL and language is not lang:
                continue
            best.offer(score, key)

    def ranked(self) -> dict[Key, list[tuple[float, RowKey]]]:
        return {key: best.ranked() for key, best in self._lists.items()}


# The channels a stranger can open a post of: a seed's, no vacancy feed's,
# and with a username — a post of a channel without one opens for its
# members alone.
_KEPT_CHANNELS = text(
    f"""
    SELECT tg_id, lang
      FROM tg_channels
     WHERE status = '{ChannelStatus.SEED.value}'
       AND kind IS DISTINCT FROM '{ChannelKind.VACANCIES.value}'
       AND username IS NOT NULL
"""
)

# Each kept post's moment and length, from the raw row beside its vector.
_POST_META = text(
    """
    SELECT e.channel_id, e.msg_id,
           (m.payload ->> 'date')::timestamptz AS moment,
           length(btrim(m.payload ->> 'message')) AS length
      FROM tg_post_embeddings e
      JOIN tg_raw_messages m
        ON m.channel_id = e.channel_id AND m.msg_id = e.msg_id
     WHERE e.model_key = :model_key AND e.channel_id = ANY(:channels)
"""
)

# Each video's moment and its channel's language.
_VIDEO_META = text(
    """
    SELECT v.video_id,
           (v.payload #>> '{snippet,publishedAt}')::timestamptz AS moment,
           c.lang AS language
      FROM yt_raw_videos v
      LEFT JOIN yt_channels c
        ON c.channel_id = v.payload #>> '{snippet,channelId}'
"""
)


def _since(now: datetime, period: Period) -> int | None:
    """Where a period opens, in milliseconds; ``None`` for all time."""
    days = period.days
    if days is None:
        return None
    return _millis(now - timedelta(days=days))


def _millis(moment: datetime | None) -> int | None:
    return None if moment is None else int(moment.timestamp() * 1000)


def _language(value: object) -> Lang | None:
    """A channel's label as a search reads it: ``en`` or ``ru``, and none
    for a channel labelled other or not at all."""
    label = getattr(value, "value", value)
    return Lang(label) if label in ("en", "ru") else None


def _scored_block(
    rows: Sequence[Row[Any]], query: NDArray[np.float32]
) -> NDArray[np.float32]:
    """A block's rows made unit and scored against the query: the stored
    vector was unit before float16 rounded it."""
    flat = np.frombuffer(
        b"".join(row.vec for row in rows), dtype="<f2"
    ).astype(np.float32)
    matrix = flat.reshape(len(rows), -1)
    matrix /= np.linalg.norm(matrix, axis=1, keepdims=True)
    return matrix @ query


def _best_per_video(
    rows: Sequence[Row[Any]], scores: NDArray[np.float32]
) -> list[_ChunkBest]:
    """Each video's best chunk in a block — a video's chunks are
    contiguous — in the block's order, the first chunk at a tie."""
    ids = np.array([row[0] for row in rows], dtype=object)
    starts = np.flatnonzero(np.concatenate(([True], ids[1:] != ids[:-1])))
    ends = np.append(starts[1:], len(ids))
    bests: list[_ChunkBest] = []
    for start, end in zip(starts, ends, strict=True):
        index = int(start) + int(np.argmax(scores[start:end]))
        bests.append((rows[index][0], float(scores[index]), rows[index][1]))
    return bests


async def _lists(
    session: AsyncSession,
    query: NDArray[np.float32],
    *,
    keys: Sequence[Key],
    top: int,
    model_key: str,
    block: int,
    now: datetime,
    without: str | None,
) -> Lists:
    """Rank the corpus against ``query`` into the lists ``keys`` name,
    leaving the video ``without`` out."""
    channels = {
        tg_id: _language(language)
        for tg_id, language in await session.execute(_KEPT_CHANNELS)
    }
    kept_ids = list(channels)
    posts_meta = {
        (channel, msg): _Post(_millis(moment), length or 0, channels[channel])
        for channel, msg, moment, length in await session.execute(
            _POST_META, {"model_key": model_key, "channels": kept_ids}
        )
    }
    videos_meta = {
        video: _Video(_millis(moment), _language(language))
        for video, moment, language in await session.execute(_VIDEO_META)
    }

    def kept(video: str) -> _Video | None:
        """A video's moments, where it is ranked at all."""
        return None if video == without else videos_meta.get(video)

    posts = _Narrow(keys, top, now)
    async for rows in blocks(
        session, _POSTS, model_key, block=block, channels=kept_ids
    ):
        scores = _scored_block(rows, query)
        for index in np.flatnonzero(scores >= posts.floor):
            pos = int(index)
            key = (rows[pos][0], rows[pos][1])
            meta = posts_meta.get(key)
            if meta is None or meta.length < MIN_POST:
                continue
            posts.offer(float(scores[pos]), key, meta.moment, meta.language)

    chunks = _Narrow(keys, top, now)

    def offer_chunk(best: _ChunkBest) -> None:
        video, score, chunk_no = best
        meta = kept(video)
        if meta is None or score < chunks.floor:
            return
        chunks.offer(score, (video, chunk_no), meta.moment, meta.language)

    # A video's chunks cut by a block's edge are settled across the two:
    # the last video of a block waits for the first of the next.
    carried: _ChunkBest | None = None
    async for rows in blocks(session, _CHUNKS, model_key, block=block):
        bests = _best_per_video(rows, _scored_block(rows, query))
        if carried is not None:
            if bests[0][0] == carried[0]:
                if carried[1] > bests[0][1]:
                    bests[0] = carried
            else:
                offer_chunk(carried)
        carried = bests.pop()
        for best in bests:
            offer_chunk(best)
    if carried is not None:
        offer_chunk(carried)

    # Titles with descriptions, summaries and the Russian text beside
    # them are few, and read whole as the console reads them.
    whole: list[_Narrow] = []
    for kind in (_VIDEOS, _SUMMARIES, _SUMMARIES_RU):
        narrow = _Narrow(keys, top, now)
        scored = await _scored(session, kind, query, model_key)
        for index in np.flatnonzero(scored.scores >= narrow.floor):
            video = scored.keys[index][0]
            assert isinstance(video, str)
            video_meta = kept(video)
            if video_meta is None:
                continue
            narrow.offer(
                float(scored.scores[index]),
                (video,),
                video_meta.moment,
                video_meta.language,
            )
        whole.append(narrow)
    titles, summaries, russian = whole

    # A video is one candidate by the best of its four vectors — the
    # kinds' order at a tie, as the console's.
    candidates: dict[Key, list[Candidate]] = {}
    for key in keys:
        by_video: dict[str, Candidate] = {}
        for narrow in (titles, summaries, russian, chunks):
            for score, row_key in narrow.ranked()[key]:
                video = row_key[0]
                assert isinstance(video, str)
                if video not in by_video or score > by_video[video].score:
                    by_video[video] = Candidate(score, YOUTUBE, row_key)
        candidates[key] = [
            Candidate(score, TELEGRAM, row_key)
            for score, row_key in posts.ranked()[key]
        ] + sorted(
            by_video.values(), key=lambda found: found.score, reverse=True
        )[:top]
    # The lines of every list read once, for the union of their keys.
    unique: dict[RowKey, Candidate] = {}
    for found in candidates.values():
        for candidate in found:
            unique.setdefault(candidate.key, candidate)
    hits_by_key = await lines(session, list(unique.values()))

    def kept_hits(key: Key, platform: str) -> tuple[Hit, ...]:
        return tuple(
            hits_by_key[candidate.key]
            for candidate in candidates[key]
            if candidate.platform == platform and candidate.key in hits_by_key
        )

    return Lists(
        posts={key: kept_hits(key, TELEGRAM) for key in keys},
        videos={key: kept_hits(key, YOUTUBE) for key in keys},
    )


async def rank(
    database: Database,
    model: EmbeddingModel,
    query: str,
    *,
    top: int = 20,
    model_key: str = MODEL_KEY,
    block: int = BLOCK,
    now: datetime | None = None,
) -> Lists:
    """The corpus ranked against ``query``, into every list a results
    message's rows can ask for; a period counts back from ``now``."""
    vector = decode(model.embed_query(query))
    async with database.session() as session:
        return await _lists(
            session,
            vector,
            keys=EVERY,
            top=top,
            model_key=model_key,
            block=block,
            now=now or datetime.now(UTC),
            without=None,
        )


async def rank_against(
    database: Database,
    vector: NDArray[np.float32],
    *,
    keys: Sequence[Key] = ONE,
    without: str | None = None,
    top: int = 5,
    model_key: str = MODEL_KEY,
    block: int = BLOCK,
    now: datetime | None = None,
) -> Lists:
    """The corpus ranked against a vector brought by the caller — no
    model run — with the video ``without`` left out."""
    async with database.session() as session:
        return await _lists(
            session,
            vector,
            keys=tuple(keys),
            top=top,
            model_key=model_key,
            block=block,
            now=now or datetime.now(UTC),
            without=without,
        )
