"""Ranking the texts against one query, from the sources asked for.

The query is embedded with the configured model, and the vectors of
every kind asked for — Telegram posts; YouTube titles with descriptions;
YouTube video summaries; YouTube subtitle chunks — are scored by cosine: numpy over the whole
corpus, brute force, well under a second of arithmetic at a million
rows. Vectors of a different ``model_key`` are not ranked: they are not
in the query's space, and the job's next run re-embeds them anyway.

What the memory holds is the matrix and little else. Rows come in blocks
by primary key, each filling its place and dropped, and what a result
line prints is read after the ranking, for the rows that rank: the
fields of every row at once were what grew with the corpus.

A video is one candidate — by the best of its title and description,
its summary and its chunks — so that one long video cannot fill a list
with its moments. A hit by a chunk carries the chunk's time in the video
and links to the video at it; one by its title or its summary is listed
with the title, and links to the video. Both sources together rank by one cosine, as
either does alone.
"""

import enum
from collections.abc import Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

import numpy as np
from numpy.typing import NDArray
from sqlalchemy import bindparam, text
from sqlalchemy.engine import Row
from sqlalchemy.ext.asyncio import AsyncSession

from itgraph.embed.model import MODEL_KEY, EmbeddingModel

if TYPE_CHECKING:
    from itgraph.db.session import Database

TELEGRAM = "telegram"
YOUTUBE = "youtube"

# How much of a text a result line shows. A head, not the whole text:
# the line exists to recognise the post, not to read it.
TEXT_HEAD = 80

# Rows come to the matrix in blocks by primary key: a block is held,
# filled in and dropped. Megabytes at a time, where the corpus at the
# end of the subtitles backfill is about a million rows.
BLOCK = 20_000

# The key every row of a kind comes after, so that the first block
# starts at the first row: below any bigint, and before any video id.
FIRST_POST = (-9_223_372_036_854_775_808, -9_223_372_036_854_775_808)
FIRST_VIDEO = ("",)
FIRST_CHUNK = ("", 0)


class Source(enum.StrEnum):
    """Where a search looks: Telegram, YouTube, or both."""

    TG = "tg"
    YT = "yt"
    ALL = "all"

    @property
    def telegram(self) -> bool:
        return self is not Source.YT

    @property
    def youtube(self) -> bool:
        return self is not Source.TG


@dataclass(frozen=True)
class Hit:
    """One ranked text, with everything its line prints.

    ``at`` is a fragment's time in its video, and none for a post or a
    video found by its title.
    """

    platform: str
    channel: str
    date: str
    body_head: str
    link: str
    score: float
    at: str | None = None


@dataclass(frozen=True)
class _Kind:
    """One kind of embedding: counted, then read by its primary key."""

    count: str
    rows: str
    first: tuple[int | str, ...]


_POSTS = _Kind(
    count="SELECT count(*) FROM tg_post_embeddings WHERE model_key = :model_key",
    rows="""
        SELECT channel_id, msg_id, vec
          FROM tg_post_embeddings
         WHERE model_key = :model_key
           AND (channel_id, msg_id) > (:after_0, :after_1)
         ORDER BY channel_id, msg_id
         LIMIT :block
    """,
    first=FIRST_POST,
)

_VIDEOS = _Kind(
    count="SELECT count(*) FROM yt_video_embeddings WHERE model_key = :model_key",
    rows="""
        SELECT video_id, vec
          FROM yt_video_embeddings
         WHERE model_key = :model_key
           AND (video_id) > (:after_0)
         ORDER BY video_id
         LIMIT :block
    """,
    first=FIRST_VIDEO,
)

# A video's chunks rank under the model its row names, where a chunk
# holds no name of its own.
_CHUNKS = _Kind(
    count="""
        SELECT count(*)
          FROM yt_subtitle_chunk_embeddings c
          JOIN yt_subtitle_embeddings e ON e.video_id = c.video_id
         WHERE e.model_key = :model_key
    """,
    rows="""
        SELECT c.video_id, c.chunk_no, c.vec
          FROM yt_subtitle_chunk_embeddings c
          JOIN yt_subtitle_embeddings e ON e.video_id = c.video_id
         WHERE e.model_key = :model_key
           AND (c.video_id, c.chunk_no) > (:after_0, :after_1)
         ORDER BY c.video_id, c.chunk_no
         LIMIT :block
    """,
    first=FIRST_CHUNK,
)


# A video's summary ranks under the model its row names, beside its
# vector. Its key is the title's — the video alone — so its line prints
# the title and a link without a time.
_SUMMARIES = _Kind(
    count=(
        "SELECT count(*) FROM yt_video_summaries WHERE model_key = :model_key"
    ),
    rows="""
        SELECT video_id, vec
          FROM yt_video_summaries
         WHERE model_key = :model_key
           AND (video_id) > (:after_0)
         ORDER BY video_id
         LIMIT :block
    """,
    first=FIRST_VIDEO,
)


@dataclass(frozen=True)
class _Scored:
    """One kind's rows as scored, in the order they were read: by key."""

    scores: NDArray[np.float32]
    keys: list[tuple[int | str, ...]]


@dataclass(frozen=True)
class _Candidate:
    """A row that ranks: its score, its platform and its key.

    A YouTube candidate's key is the video alone when it was found by
    its title and description or by its summary, and the video with the
    chunk's number when by a chunk.
    """

    score: float
    platform: str
    key: tuple[int | str, ...]


def post_link(channel_id: int, msg_id: int, username: str | None) -> str:
    """A message's address: by username where the channel has one.

    The ``t.me/c/<id>/…`` form reaches channels without a username, and
    its id is the bare channel id Telethon reports — the form this
    project stores — not the ``-100``-prefixed one.
    """
    if username:
        return f"https://t.me/{username}/{msg_id}"
    return f"https://t.me/c/{channel_id}/{msg_id}"


def video_link(video_id: str, seconds: int | None = None) -> str:
    """A video's address, opened ``seconds`` into it where that is given."""
    link = f"https://www.youtube.com/watch?v={video_id}"
    return link if seconds is None else f"{link}&t={seconds}s"


def _head(body: str | None) -> str:
    """The first line's worth of a text, on one line."""
    flat = " ".join((body or "").split())
    return flat[:TEXT_HEAD]


def _clock(seconds: int) -> str:
    """A time into a video as a person reads one: 12:34, or 1:02:03."""
    hours, rest = divmod(seconds, 3600)
    minutes, secs = divmod(rest, 60)
    return (
        f"{hours}:{minutes:02d}:{secs:02d}"
        if hours
        else f"{minutes}:{secs:02d}"
    )


def _decode(blob: bytes) -> NDArray[np.float32]:
    """fp16 little-endian bytes back to a unit float32 vector."""
    vector = np.frombuffer(blob, dtype="<f2").astype(np.float32)
    # Re-normalised rather than trusted: the stored vector was unit
    # before float16 rounded it, and a dot product wants it unit after.
    return vector / np.linalg.norm(vector)


async def _scored(
    session: AsyncSession,
    kind: _Kind,
    query: NDArray[np.float32],
    model_key: str,
) -> _Scored:
    """Every row of a kind made by ``model_key``, scored against the
    query, read in blocks by primary key.

    A count sizes the matrix; each block's rows fill their place and
    are dropped. Rows are unit again before they score: the stored
    vector was unit before float16 rounded it.
    """
    total = (
        await session.execute(text(kind.count), {"model_key": model_key})
    ).scalar_one()
    empty = _Scored(np.empty(0, dtype=np.float32), [])
    if not total:
        return empty
    vectors: NDArray[np.float32] | None = None
    keys: list[tuple[int | str, ...]] = []
    after = kind.first
    while len(keys) < total:
        rows = (
            await session.execute(
                text(kind.rows),
                {
                    "model_key": model_key,
                    "block": BLOCK,
                    **{f"after_{i}": value for i, value in enumerate(after)},
                },
            )
        ).all()
        if not rows:
            break  # fewer rows than were counted: the rest can wait
        for row in rows:
            if vectors is None:
                vectors = np.empty(
                    (total, len(row.vec) // 2), dtype=np.float32
                )
            vectors[len(keys)] = np.frombuffer(row.vec, dtype="<f2")
            keys.append(tuple(row[column] for column in range(len(after))))
            if len(keys) == total:
                break
        after = keys[-1]
    if vectors is None:
        return empty
    vectors = vectors[: len(keys)]
    vectors /= np.linalg.norm(vectors, axis=1, keepdims=True)
    return _Scored(vectors @ query, keys)


def _best(scored: _Scored, platform: str, top: int) -> list[_Candidate]:
    """A kind's best ``top`` rows as candidates, best first."""
    order = np.argsort(scored.scores)[::-1][:top]
    return [
        _Candidate(float(scored.scores[index]), platform, scored.keys[index])
        for index in order
    ]


def _best_chunks(scored: _Scored, top: int) -> list[_Candidate]:
    """Each video's best chunk — a chunk at most a video — best first."""
    best: dict[int | str, tuple[float, int]] = {}
    for place, (video_id, _chunk_no) in enumerate(scored.keys):
        score = float(scored.scores[place])
        if video_id not in best or score > best[video_id][0]:
            best[video_id] = (score, place)
    ranked = sorted(best.values(), reverse=True)[:top]
    return [
        _Candidate(score, YOUTUBE, scored.keys[place])
        for score, place in ranked
    ]


def _youtube(
    titles: list[_Candidate],
    summaries: list[_Candidate],
    chunks: list[_Candidate],
) -> list[_Candidate]:
    """A video one candidate: by whichever of its title and description,
    its summary and its best chunk ranks highest."""
    by_video: dict[int | str, _Candidate] = {}
    for candidate in [*titles, *summaries, *chunks]:
        video = candidate.key[0]
        if video not in by_video or candidate.score > by_video[video].score:
            by_video[video] = candidate
    return list(by_video.values())


_POST_LINES = text(
    """
    SELECT m.channel_id AS channel_id, m.msg_id AS msg_id,
           c.username AS username,
           COALESCE(c.title, c.username, c.tg_id::text) AS channel,
           m.payload ->> 'date' AS date,
           left(m.payload ->> 'message', 200) AS body
      FROM tg_raw_messages m
      LEFT JOIN tg_channels c ON c.tg_id = m.channel_id
     WHERE m.channel_id IN :channels AND m.msg_id IN :msgs
"""
).bindparams(
    bindparam("channels", expanding=True), bindparam("msgs", expanding=True)
)

_VIDEO_LINES = text(
    """
    SELECT v.video_id AS video_id,
           COALESCE(rc.payload #>> '{snippet,title}',
                    v.payload #>> '{snippet,channelId}') AS channel,
           v.payload #>> '{snippet,publishedAt}' AS date,
           left(v.payload #>> '{snippet,title}', 200) AS body
      FROM yt_raw_videos v
      LEFT JOIN yt_raw_channels rc
        ON rc.channel_id = v.payload #>> '{snippet,channelId}'
     WHERE v.video_id IN :videos
"""
).bindparams(bindparam("videos", expanding=True))

# A chunk's time and text, read from its track: the start of its first
# line, and its lines joined. Read for the rows that rank; copied into
# the embedding tables never.
_CHUNK_LINES = text(
    """
    SELECT c.video_id AS video_id, c.chunk_no AS chunk_no,
           s.lines -> c.first_line ->> 'start' AS start_ms,
           (SELECT left(string_agg(line ->> 'text', ' '), 200)
              FROM jsonb_array_elements(s.lines)
                   WITH ORDINALITY AS t(line, position)
             WHERE position > c.first_line AND position <= c.last_line + 1
           ) AS body
      FROM yt_subtitle_chunk_embeddings c
      JOIN yt_subtitle_embeddings e ON e.video_id = c.video_id
      JOIN yt_raw_subtitles s
        ON s.video_id = e.video_id AND s.lang = e.lang
     WHERE c.video_id IN :videos
"""
).bindparams(bindparam("videos", expanding=True))


def _keyed(
    rows: Sequence[Row[Any]], columns: int
) -> dict[tuple[Any, ...], Row[Any]]:
    """Rows by the first ``columns`` of what each holds."""
    return {
        tuple(row[column] for column in range(columns)): row for row in rows
    }


async def _lines(
    session: AsyncSession, candidates: Sequence[_Candidate]
) -> dict[tuple[Any, ...], Hit]:
    """What each candidate's line prints, read for the candidates alone.

    Keyed by the candidate's key; a candidate whose raw row is gone by
    the time it is read is simply not among them.
    """
    posts = [
        candidate for candidate in candidates if candidate.platform == TELEGRAM
    ]
    found = [
        candidate for candidate in candidates if candidate.platform == YOUTUBE
    ]
    videos = {candidate.key[0] for candidate in found}
    chunks = {
        candidate.key[0] for candidate in found if len(candidate.key) == 2
    }
    # The posts' query takes a channel list and a message list, so it
    # can answer more pairs than were asked: the pairs asked are kept.
    # Nothing is asked of a list that is empty.
    wanted = {candidate.key for candidate in posts}
    answered: dict[tuple[Any, ...], Row[Any]] = {}
    if wanted:
        answered = _keyed(
            (
                await session.execute(
                    _POST_LINES,
                    {
                        "channels": sorted({key[0] for key in wanted}),
                        "msgs": sorted({key[1] for key in wanted}),
                    },
                )
            ).all(),
            2,
        )
    post_rows = {key: row for key, row in answered.items() if key in wanted}
    video_rows = (
        _keyed(
            (
                await session.execute(_VIDEO_LINES, {"videos": sorted(videos)})
            ).all(),
            1,
        )
        if videos
        else {}
    )
    chunk_rows = (
        _keyed(
            (
                await session.execute(_CHUNK_LINES, {"videos": sorted(chunks)})
            ).all(),
            2,
        )
        if chunks
        else {}
    )
    lines: dict[tuple[Any, ...], Hit] = {}
    for candidate in candidates:
        if candidate.platform == TELEGRAM:
            row = post_rows.get(candidate.key)
            if row is not None:
                lines[candidate.key] = Hit(
                    platform=TELEGRAM,
                    channel=row.channel,
                    date=(row.date or "")[:10],
                    body_head=_head(row.body),
                    link=post_link(row.channel_id, row.msg_id, row.username),
                    score=candidate.score,
                )
            continue
        video = video_rows.get((candidate.key[0],))
        if video is None:
            continue
        if len(candidate.key) == 1:
            lines[candidate.key] = Hit(
                platform=YOUTUBE,
                channel=video.channel,
                date=(video.date or "")[:10],
                body_head=_head(video.body),
                link=video_link(video.video_id),
                score=candidate.score,
            )
            continue
        chunk = chunk_rows.get(candidate.key)
        if chunk is not None:
            seconds = int(chunk.start_ms) // 1000
            lines[candidate.key] = Hit(
                platform=YOUTUBE,
                channel=video.channel,
                date=(video.date or "")[:10],
                body_head=_head(chunk.body),
                link=video_link(video.video_id, seconds),
                score=candidate.score,
                at=_clock(seconds),
            )
    return lines


async def search(
    database: Database,
    model: EmbeddingModel,
    query: str,
    *,
    top: int = 20,
    source: Source = Source.ALL,
    model_key: str = MODEL_KEY,
) -> list[Hit]:
    """The sources' texts ranked against ``query``, best first.

    Empty when there is nothing to search — no vector made by the
    configured model in the sources asked for — which is a clean state,
    not an error.
    """
    vector = _decode(model.embed_query(query))
    async with database.session() as session:
        telegram: list[_Candidate] = []
        youtube: list[_Candidate] = []
        if source.telegram:
            scored = await _scored(session, _POSTS, vector, model_key)
            telegram = _best(scored, TELEGRAM, top)
        if source.youtube:
            titles = _best(
                await _scored(session, _VIDEOS, vector, model_key),
                YOUTUBE,
                top,
            )
            summaries = _best(
                await _scored(session, _SUMMARIES, vector, model_key),
                YOUTUBE,
                top,
            )
            chunks = _best_chunks(
                await _scored(session, _CHUNKS, vector, model_key), top
            )
            youtube = _youtube(titles, summaries, chunks)
        # Both lists are best first; the stable sort keeps Telegram ahead
        # of YouTube at a tie.
        candidates = sorted(
            telegram + youtube,
            key=lambda candidate: candidate.score,
            reverse=True,
        )[:top]
        lines = await _lines(session, candidates)
    return [
        lines[candidate.key]
        for candidate in candidates
        if candidate.key in lines
    ]
