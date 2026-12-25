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

The query's words are looked for first (``embed.words``): in a post's
text, in a video's title and description, in its summary with the
Russian text beside it and in its subtitles as one text, a word held by
more than one row in five hundred of its kind left out. A row holding what
remains is ranked by the words it holds — the more, and the rarer,
first — and a list is two rankings fused by rank, ``1 / (60 + place by
meaning) + 1 / (60 + place by words)``, each keeping its best hundred
and a tie going to the meaning's order. A video found by a word said in
its subtitles shows the moment and the fragment of its best chunk by
meaning, as any video does. Where no word is left the ranking is by
meaning alone, as it is for ``🔎 Похожее``, which brings a vector and no
text. The period, the language and a stranger's exclusions narrow the
words as they narrow the meaning.

A small model's meaning keeps to the query's language, and the corpus is
lopsided. So where the bot has the query written in the other language
too (``bot.translation``), the corpus is ranked in two lanes — a lane a
language — and every row is scored against both phrasings as it is read.
The rows of the channels labelled with a language are ranked by the
query written in it: the query's own language by the query, the other by
its translation. Rows of channels without a label stay with the query. A
lane fills ``Все языки`` and its own language's lists, by its phrasing's
meaning and by its phrasing's words, and a language filter reads its
lane's. ``Все языки`` is then the two lanes fused by rank, ``1 / (60 +
place in the lane)`` each and a tie going to the query's lane: three of
the first six rows in each language, whatever the corpus holds. With one
phrasing there is one lane, every row by the query, and the lists are as
they are without a translation.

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
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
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
from itgraph.db.tg_channels import CYRILLIC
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
    _unit_rows,
    blocks,
    lines,
)
from itgraph.embed.words import Held, counted, held, lexemes

if TYPE_CHECKING:
    from itgraph.db.session import Database

__all__ = [
    "EVERY",
    "ONE",
    "Lists",
    "Period",
    "language_of",
    "rank",
    "rank_against",
]

# A Telegram post shorter than this, trimmed, is never a result, however
# close it ranks: a caption alone — «.», «?», «ок» — says nothing a
# reader can open.
MIN_POST = 10

# Where words were found, what a list keeps of each ranking before the
# two are fused. A row outside both hundreds scores under 2/161, below
# the 1/80 that the twentieth by meaning alone keeps, so the fused
# twenty are exact.
HUNDRED = 100
# The rankings are fused by rank, 1 / (FUSE + place) each — the constant
# two search channels are usually fused with. It lets a row first by
# words and far by meaning reach the top, and keeps the meaning's own
# first rows there.
FUSE = 60

# A query is classed with the channels by the letters it holds.
_CYRILLIC = re.compile(CYRILLIC)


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
# What a list holds: a row with the place a search fused it to, where it
# fused any.
type Listed = tuple[Candidate, float | None]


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
        tie, as the console's stable sort keeps them. By one place a
        search fused each row to: by meaning and by words where words
        were found, over the two languages' lanes under ``Все языки``
        where the query was translated; by the score, where neither."""
        both = (*self.posts[period, lang], *self.videos[period, lang])
        return sorted(
            both,
            key=lambda hit: hit.fused if hit.fused is not None else hit.score,
            reverse=True,
        )


class _Post(NamedTuple):
    moment: int | None  # milliseconds since the epoch; none where unreadable
    length: int
    language: Lang | None


class _Video(NamedTuple):
    moment: int | None
    language: Lang | None


type _ChunkBest = tuple[str, float, int]  # video, score, chunk number

# How a row ranks by the words it holds: how many of the query's, what
# they weigh together, and — among rows holding the same — its score by
# meaning.
type _ByWords = tuple[int, float, float]


class _Ranked(NamedTuple):
    """A row of one list: its score by meaning, its key and, where words
    were found, the place the two rankings fused it to."""

    score: float
    key: RowKey
    fused: float | None = None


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


def _fuse(
    meaning: Sequence[RowKey], words: Sequence[RowKey]
) -> dict[RowKey, float]:
    """Two rankings of one list by rank: a row's place in each is worth
    ``1 / (FUSE + place)``, and a row in one ranking alone keeps that one
    term."""
    fused: dict[RowKey, float] = {}
    for place, key in enumerate(meaning, 1):
        fused[key] = 1 / (FUSE + place)
    for place, key in enumerate(words, 1):
        fused[key] = fused.get(key, 0.0) + 1 / (FUSE + place)
    return fused


class _Words:
    """Every list's rows holding the query's words, to be ranked by them
    beside the list's ranking by meaning."""

    def __init__(
        self, keys: Sequence[Key], sinces: dict[Period, int | None]
    ) -> None:
        self._rows: dict[Key, list[tuple[_ByWords, int, RowKey]]] = {
            key: [] for key in keys
        }
        self._sinces = sinces
        self._read = count()
        # What each row scores by meaning.
        self._scores: dict[RowKey, float] = {}

    def offer(
        self,
        by_words: _ByWords,
        score: float,
        key: RowKey,
        moment: int | None,
        language: Lang | None,
    ) -> None:
        """Offer a row to every list it belongs to — those of its period
        and of its language, as a row by meaning is."""
        self._scores.setdefault(key, score)
        for (period, lang), rows in self._rows.items():
            since = self._sinces[period]
            if since is not None and (moment is None or moment < since):
                continue
            if lang is not Lang.ALL and language is not lang:
                continue
            rows.append((by_words, next(self._read), key))

    def fuse(
        self, key: Key, meaning: list[tuple[float, RowKey]]
    ) -> list[_Ranked]:
        """The list's two rankings fused, best first: its best hundred by
        the words, then by rank; a tie goes to the meaning's order, and a
        row the meaning's hundred does not keep comes after one it does."""
        best_by_words = sorted(
            self._rows[key], key=lambda row: (row[0], -row[1]), reverse=True
        )[:HUNDRED]
        fused = _fuse(
            [row_key for _, row_key in meaning],
            [row_key for _, _, row_key in best_by_words],
        )
        places = {
            row_key: place for place, (_, row_key) in enumerate(meaning, 1)
        }
        scores = {row_key: score for score, row_key in meaning} | self._scores
        return [
            _Ranked(scores[row_key], row_key, fused[row_key])
            for row_key in sorted(
                fused,
                key=lambda row_key: (
                    -fused[row_key],
                    places.get(row_key, inf),
                ),
            )
        ]


class _Narrow:
    """One kind's lists, one for every period and language asked.

    By ``words`` a list keeps its best hundred by meaning and its best
    hundred of the rows holding the query's words, and comes out fused;
    without, its best ``top`` by meaning alone.
    """

    def __init__(
        self,
        keys: Sequence[Key],
        top: int,
        now: datetime,
        *,
        words: bool = False,
    ) -> None:
        self._top = top
        self._lists = {
            key: _Best(max(HUNDRED, top) if words else top) for key in keys
        }
        self._sinces = {
            period: _since(now, period) for period in {p for p, _ in keys}
        }
        self._words = _Words(keys, self._sinces) if words else None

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

    def offer_in(self, key: Key, score: float, row_key: RowKey) -> None:
        """Offer a row to one list alone, which it is known to belong
        to."""
        self._lists[key].offer(score, row_key)

    def offer_words(
        self,
        by_words: _ByWords,
        score: float,
        key: RowKey,
        moment: int | None,
        language: Lang | None,
    ) -> None:
        """Offer a row holding the query's words to every list it belongs
        to, ranked by them."""
        assert self._words is not None
        self._words.offer(by_words, score, key, moment, language)

    def ranked(self) -> dict[Key, list[_Ranked]]:
        if self._words is None:
            return {
                key: [
                    _Ranked(score, row_key) for score, row_key in best.ranked()
                ]
                for key, best in self._lists.items()
            }
        return {
            key: self._words.fuse(key, best.ranked())[: self._top]
            for key, best in self._lists.items()
        }


@dataclass(frozen=True)
class _Phrasing:
    """A query as written in one language: its vector, the lexemes of its
    words, and the language of the channels whose rows it ranks — ``ru``
    or ``en`` where a search has both phrasings, and ``None`` where one
    ranks every row."""

    vector: NDArray[np.float32]
    language: Lang | None = None
    words: Sequence[str] = ()


class _Lane:
    """One phrasing of a query at work: the lists it fills, and what they
    need to be filled.

    A row of a channel labelled with the phrasing's language is the
    lane's. A row of a channel without a label — or labelled otherwise —
    is the query's lane's, the first: nothing says which phrasing fits it,
    and it was ranked by the query before any was translated. A lane of
    no language ranks every row, and fills every list.

    Where a word of the phrasing is held anywhere, every list of both
    platforms keeps the best hundred of each ranking and comes out fused:
    ``All`` merges a pair by the place a row was fused to, and a kind
    with no word left keeps the meaning's term alone. The video kinds are
    read deeper for it; the posts never are.
    """

    def __init__(
        self,
        phrasing: _Phrasing,
        words: Held,
        keys: Sequence[Key],
        top: int,
        now: datetime,
    ) -> None:
        self.vector = phrasing.vector
        self.language = phrasing.language
        self.keys = _lane_keys(keys, phrasing.language)
        self.key_set = frozenset(self.keys)
        self.words = words
        fused = bool(words)
        self.depth = max(HUNDRED, top) if fused else top
        self.posts = _Narrow(self.keys, top, now, words=fused)
        self.chunks = _Narrow(self.keys, self.depth, now)
        self.videos = _Narrow(self.keys, top, now, words=fused)
        # What a row holding a word scores by meaning.
        self.scored: dict[RowKey, float] = {}
        self.by_video_of: dict[Key, dict[str, Candidate]] = {}

    def takes(self, language: Lang | None) -> bool:
        """Whether a row of a channel so labelled is the lane's."""
        return (
            self.language is None
            or language is None
            or language is self.language
        )

    def rank_videos(
        self,
        titles: _Narrow,
        summaries: _Narrow,
        russian: _Narrow,
        kept: Callable[[str], _Video | None],
    ) -> None:
        """Offer the videos: a video is one candidate by the best of its
        four vectors — the kinds' order at a tie, as the console's — and a
        list of videos is their order by meaning, fused with the videos
        holding the phrasing's words."""
        best_of = [
            narrow.ranked()
            for narrow in (titles, summaries, russian, self.chunks)
        ]
        for key in self.keys:
            by_video: dict[str, Candidate] = {}
            for ranked_kind in best_of:
                for ranked in ranked_kind[key]:
                    video = ranked.key[0]
                    assert isinstance(video, str)
                    if (
                        video not in by_video
                        or ranked.score > by_video[video].score
                    ):
                        by_video[video] = Candidate(
                            ranked.score, YOUTUBE, ranked.key
                        )
            # Offered best first, so that read order is the meaning's.
            for candidate in sorted(
                by_video.values(), key=lambda one: one.score, reverse=True
            ):
                self.videos.offer_in(key, candidate.score, (candidate.key[0],))
            self.by_video_of[key] = by_video
        # The videos holding words, offered by key: a tie between them by
        # the words and by meaning is read in the order the vectors come.
        for video, held_words in sorted(self.words.videos.items()):
            meta = kept(video)
            if (
                meta is None
                or not self.takes(meta.language)
                or (video,) not in self.scored
            ):
                continue
            self.videos.offer_words(
                (
                    len(held_words),
                    self.words.weigh(YOUTUBE, held_words),
                    self.scored[(video,)],
                ),
                self.scored[(video,)],
                (video,),
                meta.moment,
                meta.language,
            )

    def listed(self, key: Key) -> list[Listed]:
        """One of the lane's lists: its posts and then its videos, best
        first, each with the place the lane fused it to where words were
        found."""
        by_video = self.by_video_of[key]
        return [
            (Candidate(ranked.score, TELEGRAM, ranked.key), ranked.fused)
            for ranked in self.posts.ranked()[key]
        ] + [
            (by_video[ranked.key[0]], ranked.fused)
            for ranked in self.videos.ranked()[key]
        ]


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


def language_of(text: str) -> Lang:
    """The language a text is classed with, by the rule that labels the
    channels: Russian where it holds a Cyrillic letter, and English where
    it holds none — whatever else it holds."""
    return Lang.RU if _CYRILLIC.search(text) else Lang.EN


def _lane_keys(keys: Sequence[Key], language: Lang | None) -> tuple[Key, ...]:
    """The lists a lane fills: ``Все языки`` and its own language's where
    it has one, and every list where it has none."""
    if language is None:
        return tuple(keys)
    return tuple(
        (period, lang) for period, lang in keys if lang in (Lang.ALL, language)
    )


def _one_value(listed: Sequence[Listed]) -> list[Listed]:
    """A lane's posts and videos as one order, best first: by the place
    its words fused a row to where any were found, and by the score where
    none were — as ``Lists.merged`` orders a list, posts first at a
    tie."""
    return sorted(
        listed,
        key=lambda row: row[1] if row[1] is not None else row[0].score,
        reverse=True,
    )


def _balanced(
    lanes: Sequence[Sequence[Listed]], top: int
) -> list[tuple[Candidate, float]]:
    """``Все языки`` from what each lane made of it: every lane's posts
    and videos as one order by one value, and the lanes fused by rank —
    a row's place in its lane worth ``1 / (FUSE + place)``, a tie going
    to the query's lane, the first. The best ``top`` are exact: the best
    twenty of a union lie among the best twenty of its parts."""
    fused: dict[RowKey, float] = {}
    # Where a row was placed: its lane, and its place in it.
    placed: dict[RowKey, tuple[int, int]] = {}
    order: list[Candidate] = []
    for lane, listed in enumerate(lanes):
        for place, (candidate, _) in enumerate(_one_value(listed)[:top], 1):
            if candidate.key not in fused:
                order.append(candidate)
            fused[candidate.key] = fused.get(candidate.key, 0.0) + 1 / (
                FUSE + place
            )
            placed.setdefault(candidate.key, (lane, place))
    return [
        (candidate, fused[candidate.key])
        for candidate in sorted(
            order, key=lambda one: (-fused[one.key], placed[one.key])
        )
    ][:top]


def _scored_block(
    rows: Sequence[Row[Any]], queries: NDArray[np.float32]
) -> NDArray[np.float32]:
    """A block's rows made unit and scored against every phrasing — a
    column a phrasing: the stored vector was unit before float16 rounded
    it."""
    flat = np.frombuffer(
        b"".join(row.vec for row in rows), dtype="<f2"
    ).astype(np.float32)
    matrix = flat.reshape(len(rows), -1)
    matrix /= np.linalg.norm(matrix, axis=1, keepdims=True)
    return matrix @ queries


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
    phrasings: Sequence[_Phrasing],
    *,
    keys: Sequence[Key],
    top: int,
    model_key: str,
    block: int,
    now: datetime,
    without: str | None,
) -> Lists:
    """Rank the corpus into the lists ``keys`` name — in a lane a
    phrasing, by meaning and by its words together — leaving the video
    ``without`` out."""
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

    # The words before the vectors: a probe reads a few rows from an
    # index, and what it finds decides how deep a list keeps its meaning.
    # The three counts a search reads are every phrasing's, read once.
    counts = (
        await counted(session, model_key)
        if any(phrasing.words for phrasing in phrasings)
        else None
    )
    lanes = [
        _Lane(
            phrasing,
            await held(
                session,
                phrasing.words,
                channels=kept_ids,
                posts=len(posts_meta),
                model_key=model_key,
                counts=counts,
            ),
            keys,
            top,
            now,
        )
        for phrasing in phrasings
    ]
    # The vectors are read once, and every row is scored against every
    # phrasing as it comes: a column a phrasing.
    queries = np.column_stack([lane.vector for lane in lanes])

    async for rows in blocks(
        session, _POSTS, model_key, block=block, channels=kept_ids
    ):
        scores = _scored_block(rows, queries)
        for at_lane, lane in enumerate(lanes):
            column = scores[:, at_lane]
            if lane.words.posts:
                # A held post's score by meaning, found by its place
                # among the block's rows.
                at = {
                    (row[0], row[1]): index
                    for index, row in enumerate(rows)
                    if (row[0], row[1]) in lane.words.posts
                }
                for key in at:
                    lane.scored[key] = float(column[at[key]])
            for index in np.flatnonzero(column >= lane.posts.floor):
                pos = int(index)
                key = (rows[pos][0], rows[pos][1])
                meta = posts_meta.get(key)
                if (
                    meta is None
                    or meta.length < MIN_POST
                    or not lane.takes(meta.language)
                ):
                    continue
                lane.posts.offer(
                    float(column[pos]), key, meta.moment, meta.language
                )
    # The rows holding words, offered by key: a tie between them by the
    # words and by meaning is read in the order the vectors come.
    for lane in lanes:
        for key, held_words in sorted(lane.words.posts.items()):
            meta = posts_meta.get(key)
            if (
                meta is None
                or meta.length < MIN_POST
                or key not in lane.scored
                or not lane.takes(meta.language)
            ):
                continue
            lane.posts.offer_words(
                (
                    len(held_words),
                    lane.words.weigh(TELEGRAM, held_words),
                    lane.scored[key],
                ),
                lane.scored[key],
                key,
                meta.moment,
                meta.language,
            )

    def offer_chunk(lane: _Lane, best: _ChunkBest) -> None:
        video, score, chunk_no = best
        meta = kept(video)
        if (
            meta is None
            or score < lane.chunks.floor
            or not lane.takes(meta.language)
        ):
            return
        lane.chunks.offer(score, (video, chunk_no), meta.moment, meta.language)

    # A video's chunks cut by a block's edge are settled across the two:
    # the last video of a block waits for the first of the next.
    carried: list[_ChunkBest | None] = [None] * len(lanes)
    async for rows in blocks(session, _CHUNKS, model_key, block=block):
        scores = _scored_block(rows, queries)
        for at_lane, lane in enumerate(lanes):
            # A video's best chunk of the block: the most it scores by
            # meaning anywhere.
            bests = _best_per_video(rows, scores[:, at_lane])
            for video, score, _chunk_no in bests:
                if video in lane.words.videos:
                    video_key = (video,)
                    lane.scored[video_key] = max(
                        lane.scored.get(video_key, -inf), score
                    )
            carried_best = carried[at_lane]
            if carried_best is not None:
                if bests[0][0] == carried_best[0]:
                    if carried_best[1] > bests[0][1]:
                        bests[0] = carried_best
                else:
                    offer_chunk(lane, carried_best)
            carried[at_lane] = bests.pop()
            for best in bests:
                offer_chunk(lane, best)
    for lane, carried_best in zip(lanes, carried, strict=True):
        if carried_best is not None:
            offer_chunk(lane, carried_best)

    # Titles with descriptions, summaries and the Russian text beside
    # them are few, and read whole as the console reads them — once,
    # scored against every phrasing.
    whole: list[list[_Narrow]] = []
    for kind in (_VIDEOS, _SUMMARIES, _SUMMARIES_RU):
        read = await _unit_rows(session, kind, model_key)
        scores = (
            read.vectors @ queries
            if read.keys
            else np.empty((0, len(lanes)), dtype=np.float32)
        )
        narrows: list[_Narrow] = []
        for at_lane, lane in enumerate(lanes):
            narrow = _Narrow(lane.keys, lane.depth, now)
            column = scores[:, at_lane]
            if lane.words.videos:
                for place, found in enumerate(read.keys):
                    if found[0] in lane.words.videos:
                        video_key = (found[0],)
                        lane.scored[video_key] = max(
                            lane.scored.get(video_key, -inf),
                            float(column[place]),
                        )
            for index in np.flatnonzero(column >= narrow.floor):
                found_video = read.keys[index][0]
                assert isinstance(found_video, str)
                video_meta = kept(found_video)
                if video_meta is None or not lane.takes(video_meta.language):
                    continue
                narrow.offer(
                    float(column[index]),
                    (found_video,),
                    video_meta.moment,
                    video_meta.language,
                )
            narrows.append(narrow)
        whole.append(narrows)
    for at_lane, lane in enumerate(lanes):
        titles, summaries, russian = (narrows[at_lane] for narrows in whole)
        lane.rank_videos(titles, summaries, russian, kept)

    # The lists: a language filter's are its lane's, and `Все языки`,
    # where there are two lanes, is both of them fused by rank.
    candidates: dict[Key, Sequence[Listed]] = {}
    for key in keys:
        holding = [lane.listed(key) for lane in lanes if key in lane.key_set]
        candidates[key] = (
            holding[0] if len(holding) == 1 else _balanced(holding, top)
        )

    # The lines of every list read once, for the union of their keys.
    unique: dict[RowKey, Candidate] = {}
    for listed in candidates.values():
        for candidate, _ in listed:
            unique.setdefault(candidate.key, candidate)
    hits_by_key = await lines(session, list(unique.values()))

    def kept_hits(key: Key, platform: str) -> tuple[Hit, ...]:
        return tuple(
            hit if fused_at is None else replace(hit, fused=fused_at)
            for candidate, fused_at in candidates[key]
            if candidate.platform == platform
            and (hit := hits_by_key.get(candidate.key)) is not None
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
    translated: str | None = None,
    top: int = 20,
    model_key: str = MODEL_KEY,
    block: int = BLOCK,
    now: datetime | None = None,
) -> Lists:
    """The corpus ranked against ``query`` — by its meaning and by its
    words together, into every list a results message's rows can ask
    for; a period counts back from ``now``.

    Where ``translated`` is the query written in the other language, the
    channels of that language are ranked by it, and ``Все языки`` is the
    two languages' rankings fused by rank.
    """
    vector = decode(model.embed_query(query))
    async with database.session() as session:
        words = await lexemes(session, query)
        at = now or datetime.now(UTC)
        if translated is None:
            return await _lists(
                session,
                (_Phrasing(vector, None, words),),
                keys=EVERY,
                top=top,
                model_key=model_key,
                block=block,
                now=at,
                without=None,
            )
        own = language_of(query)
        return await _lists(
            session,
            (
                _Phrasing(vector, own, words),
                _Phrasing(
                    decode(model.embed_query(translated)),
                    Lang.EN if own is Lang.RU else Lang.RU,
                    await lexemes(session, translated),
                ),
            ),
            keys=EVERY,
            top=top,
            model_key=model_key,
            block=block,
            now=at,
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
    model run, and no words — with the video ``without`` left out."""
    async with database.session() as session:
        return await _lists(
            session,
            (_Phrasing(vector, None),),
            keys=tuple(keys),
            top=top,
            model_key=model_key,
            block=block,
            now=now or datetime.now(UTC),
            without=without,
        )
