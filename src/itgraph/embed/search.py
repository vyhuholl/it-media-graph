"""Ranking the texts against one query, from the sources asked for.

The query is embedded with the configured model, and the vectors of
every kind asked for — Telegram posts; YouTube titles with descriptions;
YouTube video summaries; the Russian text beside a summary; YouTube
subtitle chunks — are scored by cosine: numpy over the whole
corpus, brute force, well under a second of arithmetic at a million
rows. Vectors of a different ``model_key`` are not ranked: they are not
in the query's space, and the job's next run re-embeds them anyway.

What the memory holds is the matrix and little else. Rows come in blocks
by primary key, each filling its place and dropped, and what a result
line prints is read after the ranking, for the rows that rank: the
fields of every row at once were what grew with the corpus. The matrix
is made unit in place, a row at a time — never beside a copy of itself
(``_unit_rows``).

Searched within a range of instants, every vector is still scored: the
vectors are the cheap part to read and the dates the dear one. The keys
of the texts published within the range are then read once from each
source's raw table, and the scored rows outside them are dropped before
the best are chosen — a video's day being that of its publication, by
whichever of its vectors it is found. The keys are what the memory
holds beside the matrix.

Searched within a language, the same: every vector is scored, and the
rows of channels of another language are dropped before the best are
chosen. A channel's language is its record's — set by review on
YouTube, worked out from its post texts on Telegram — and never a
text's: a post's by its channel, and a video's by its channel by
whichever of its vectors it is found. For Telegram the channels labelled
with the language are read once; for YouTube the videos of the channels
labelled with it, once for the four kinds.

A video is one candidate — by the best of its title and description,
its summary, the Russian text beside its summary and its chunks — so
that one long video cannot fill a list with its moments. A hit by a
chunk carries the chunk's time in the video and links to the video at it;
one by its title, its summary or its summary's Russian text is listed
with the title, and links to the video. Both sources together rank by one cosine, as
either does alone.

The bot's search (`embed.rank`) ranks the same corpus for readers, by
the same statements: ``blocks`` reads a kind as the console's ``_scored``
does, a block at a time and to whoever consumes one, and ``lines`` reads
what a candidate's line prints for the console and for the bot alike.
"""

import enum
from collections.abc import AsyncGenerator, Sequence
from contextlib import aclosing
from dataclasses import dataclass
from datetime import datetime
from itertools import compress
from typing import TYPE_CHECKING, Any

import numpy as np
from numpy.typing import NDArray
from sqlalchemy import TextClause, bindparam, text
from sqlalchemy.engine import Row
from sqlalchemy.ext.asyncio import AsyncSession

from itgraph.embed.model import MODEL_KEY, EmbeddingModel
from itgraph.embed.radar import decode

if TYPE_CHECKING:
    from itgraph.db.session import Database

TELEGRAM = "telegram"
YOUTUBE = "youtube"

# How much of a text a result line shows. A head, not the whole text:
# the line exists to recognise the post, not to read it.
TEXT_HEAD = 80
# How much of a text a hit carries beside the head: the bot's reader
# quotes more of a post or of a subtitle chunk than a console line does.
EXCERPT = 200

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


class Lang(enum.StrEnum):
    """The language of the channels a search looks in.

    A channel's language on either platform — never a text's: a video is
    found by whichever of its vectors ranks, whatever language the
    vector was made from.
    """

    EN = "en"
    RU = "ru"
    ALL = "all"


@dataclass(frozen=True)
class Hit:
    """One ranked text, with everything its line prints.

    ``at`` is a fragment's time in its video, and none for a post or a
    video found by its title. ``title`` is a video's title, for a hit
    found by a chunk of its subtitles as much as by its title, where the
    text the hit carries is the chunk's; ``excerpt`` is that text as the
    bot quotes it, longer than ``body_head``; ``published_at`` is the
    moment it was published, for a reader in another zone. ``fused`` is
    the place the bot's search fused a row to, by meaning and by words
    together (``embed.rank``), where words were found — and, under
    ``Все языки`` of a search whose query was translated, the place the
    two languages' rankings fused it to; none where the list is by
    meaning alone, and always for the console's.
    """

    platform: str
    channel: str
    date: str
    body_head: str
    link: str
    score: float
    at: str | None = None
    title: str | None = None
    excerpt: str = ""
    published_at: datetime | None = None
    fused: float | None = None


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

# The posts of the channels named alone, for the bot's search: a stranger
# can open only a seed channel's post that has a public link, and the
# others' vectors are never read. No count: `blocks` ends on a short block.
_POSTS_OF = _Kind(
    count=_POSTS.count,
    rows="""
        SELECT channel_id, msg_id, vec
          FROM tg_post_embeddings
         WHERE model_key = :model_key
           AND channel_id = ANY(:channels)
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

# The Russian text beside a summary ranks under the row's model too,
# wherever its vector is stored: a row with no Russian text has none. Its
# key is the summary's, so its line prints as a summary's does.
_SUMMARIES_RU = _Kind(
    count="""
        SELECT count(*) FROM yt_video_summaries
         WHERE model_key = :model_key AND vec_ru IS NOT NULL
    """,
    rows="""
        SELECT video_id, vec_ru AS vec
          FROM yt_video_summaries
         WHERE model_key = :model_key
           AND vec_ru IS NOT NULL
           AND (video_id) > (:after_0)
         ORDER BY video_id
         LIMIT :block
    """,
    first=FIRST_VIDEO,
)


@dataclass(frozen=True)
class _Raw:
    """A source's raw table as a range of days reads it: the keys its
    texts are known by, and the moment each was published — kept there,
    and copied beside no vector."""

    keys: str
    moment: str


_RAW_POSTS = _Raw(
    keys="SELECT channel_id, msg_id FROM tg_raw_messages",
    moment="(payload ->> 'date')::timestamptz",
)

_RAW_VIDEOS = _Raw(
    keys="SELECT video_id FROM yt_raw_videos",
    moment="(payload #>> '{snippet,publishedAt}')::timestamptz",
)

# The keys of a language's texts. A post's channel is on its record; a
# video's is on its raw row, and only a channel labelled with the
# language has its videos here — one labelled `other`, or not at all,
# is outside every language.
_LABELLED_CHANNELS = text("SELECT tg_id FROM tg_channels WHERE lang = :lang")
_LABELLED_VIDEOS = text(
    """
    SELECT v.video_id
      FROM yt_raw_videos v
      JOIN yt_channels c ON c.channel_id = v.channel_id
     WHERE c.lang = :lang
"""
)


@dataclass(frozen=True)
class _Scored:
    """One kind's rows as scored, in the order they were read: by key."""

    scores: NDArray[np.float32]
    keys: list[tuple[int | str, ...]]


@dataclass(frozen=True)
class _Rows:
    """One kind's rows as read and made unit, in the order they were
    read: by key."""

    vectors: NDArray[np.float32]
    keys: list[tuple[int | str, ...]]


@dataclass(frozen=True)
class Candidate:
    """A row that ranks: its score, its platform and its key.

    A YouTube candidate's key is the video alone when it was found by
    its title and description, by its summary or by the Russian text
    beside it, and the video with the chunk's number when by a chunk.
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
    return decode(blob)


async def blocks(
    session: AsyncSession,
    kind: _Kind,
    model_key: str,
    *,
    block: int = BLOCK,
    channels: Sequence[int] | None = None,
) -> AsyncGenerator[Sequence[Row[Any]]]:
    """A kind's rows made by ``model_key``, a block at a time, by key.

    Each block holds up to ``block`` rows after the key the last block
    ended on — the first after ``kind.first`` — each its key's columns
    and then its vector. A block shorter than that, or an empty one, ends
    the kind: no count is read first, and what a reader holds is one
    block at a time.

    Where ``channels`` is given — for the posts alone — only the posts of
    those channels are read.
    """
    statement = kind.rows
    params: dict[str, Any] = {"model_key": model_key, "block": block}
    if channels is not None:
        if kind is not _POSTS:
            raise ValueError("only the posts are read by their channels")
        statement = _POSTS_OF.rows
        params["channels"] = list(channels)
    after = kind.first
    while True:
        rows = (
            await session.execute(
                text(statement),
                {
                    **params,
                    **{f"after_{i}": value for i, value in enumerate(after)},
                },
            )
        ).all()
        if not rows:
            return
        yield rows
        if len(rows) < block:
            return  # the kind's last block
        after = tuple(rows[-1][column] for column in range(len(after)))


async def _unit_rows(
    session: AsyncSession, kind: _Kind, model_key: str
) -> _Rows:
    """Every row of a kind made by ``model_key``, made unit and read in
    blocks by primary key, each beside its key.

    A count sizes the matrix; each block's rows fill their place and
    are dropped. Rows are unit again: the stored vector was unit before
    float16 rounded it. Read for a caller that scores them against more
    than one vector — the bot's two languages' phrasings (``embed.rank``).
    """
    total = (
        await session.execute(text(kind.count), {"model_key": model_key})
    ).scalar_one()
    empty = _Rows(np.empty((0, 0), dtype=np.float32), [])
    if not total:
        return empty
    vectors: NDArray[np.float32] | None = None
    keys: list[tuple[int | str, ...]] = []
    async with aclosing(blocks(session, kind, model_key)) as coming:
        async for rows in coming:
            for row in rows:
                if vectors is None:
                    vectors = np.empty(
                        (total, len(row.vec) // 2), dtype=np.float32
                    )
                vectors[len(keys)] = np.frombuffer(row.vec, dtype="<f2")
                keys.append(
                    tuple(row[column] for column in range(len(kind.first)))
                )
                if len(keys) == total:
                    break
            if len(keys) == total:
                break
    if vectors is None:
        return empty
    vectors = vectors[: len(keys)]
    # Unit again, a row at a time: ``np.linalg.norm`` over the axes holds
    # a second matrix the size of this one for a moment, and a kind read
    # whole is the console's ceiling — the subtitle chunks' matrix is
    # 2.2 GiB at the model's 768 dimensions, beside the model, under the
    # heavy profile's 4 Gi limit.
    vectors /= np.sqrt(np.einsum("ij,ij->i", vectors, vectors))[:, None]
    return _Rows(vectors, keys)


async def _scored(
    session: AsyncSession,
    kind: _Kind,
    query: NDArray[np.float32],
    model_key: str,
) -> _Scored:
    """Every row of a kind made by ``model_key``, scored against the
    query, read in blocks by primary key."""
    rows = await _unit_rows(session, kind, model_key)
    if not rows.keys:
        return _Scored(np.empty(0, dtype=np.float32), [])
    return _Scored(rows.vectors @ query, rows.keys)


async def _published_keys(
    session: AsyncSession,
    raw: _Raw,
    since: datetime | None,
    until: datetime | None,
) -> set[tuple[int | str, ...]] | None:
    """The keys of a source's texts published within the instants, or
    ``None`` where the range is open: nothing is asked and nothing is
    dropped.

    At ``since`` or after it, and before ``until``; a half of the
    statement is left out where that end of the range is open. The
    statement casts every row's moment, so one that does not parse is
    the database's error, not a text silently outside every range.
    """
    if since is None and until is None:
        return None
    bounds = []
    if since is not None:
        bounds.append(f"{raw.moment} >= :since")
    if until is not None:
        bounds.append(f"{raw.moment} < :until")
    rows = await session.execute(
        text(f"{raw.keys} WHERE {' AND '.join(bounds)}"),
        {"since": since, "until": until},
    )
    return {tuple(row) for row in rows}


async def _of_language(
    session: AsyncSession, statement: TextClause, lang: Lang
) -> set[tuple[int | str, ...]]:
    """The keys a statement names for a language, each a tuple of one."""
    rows = await session.execute(statement, {"lang": lang.value})
    return {tuple(row) for row in rows}


def _narrowed(
    scored: _Scored, within: set[tuple[int | str, ...]], columns: int
) -> _Scored:
    """A kind's scored rows kept to the keys among ``within``, each
    matched by the first ``columns`` of its key.

    The keys are of the texts published within the days — a post's pair,
    a video's id — or of a language's channels and videos, each alone.
    A chunk's key is its video with the chunk's number, and a video is
    published once: YouTube's four kinds are matched by one column.
    """
    kept = np.fromiter(
        (key[:columns] in within for key in scored.keys),
        dtype=bool,
        count=len(scored.keys),
    )
    return _Scored(scored.scores[kept], list(compress(scored.keys, kept)))


def _best(scored: _Scored, platform: str, top: int) -> list[Candidate]:
    """A kind's best ``top`` rows as candidates, best first."""
    order = np.argsort(scored.scores)[::-1][:top]
    return [
        Candidate(float(scored.scores[index]), platform, scored.keys[index])
        for index in order
    ]


def _best_chunks(scored: _Scored, top: int) -> list[Candidate]:
    """Each video's best chunk — a chunk at most a video — best first."""
    best: dict[int | str, tuple[float, int]] = {}
    for place, (video_id, _chunk_no) in enumerate(scored.keys):
        score = float(scored.scores[place])
        if video_id not in best or score > best[video_id][0]:
            best[video_id] = (score, place)
    ranked = sorted(best.values(), reverse=True)[:top]
    return [
        Candidate(score, YOUTUBE, scored.keys[place])
        for score, place in ranked
    ]


def _youtube(
    titles: list[Candidate],
    summaries: list[Candidate],
    russian: list[Candidate],
    chunks: list[Candidate],
) -> list[Candidate]:
    """A video one candidate: by whichever of its title and description,
    its summary, the Russian text beside it and its best chunk ranks
    highest."""
    by_video: dict[int | str, Candidate] = {}
    for candidate in [*titles, *summaries, *russian, *chunks]:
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
           (m.payload ->> 'date')::timestamptz AS published_at,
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
           (v.payload #>> '{snippet,publishedAt}')::timestamptz
               AS published_at,
           left(v.payload #>> '{snippet,title}', 200) AS body
      FROM yt_raw_videos v
      LEFT JOIN yt_raw_channels rc
        ON rc.channel_id = v.payload #>> '{snippet,channelId}'
     WHERE v.video_id IN :videos
"""
).bindparams(bindparam("videos", expanding=True))

# A chunk's time and text, read from its track: the start of its first
# line, and its lines joined. Read for the chunks that rank, by video and
# number — never a video's every chunk; copied into the embedding tables
# never.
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
     WHERE (c.video_id, c.chunk_no) IN :chunks
"""
).bindparams(bindparam("chunks", expanding=True))


def _keyed(
    rows: Sequence[Row[Any]], columns: int
) -> dict[tuple[Any, ...], Row[Any]]:
    """Rows by the first ``columns`` of what each holds."""
    return {
        tuple(row[column] for column in range(columns)): row for row in rows
    }


def _flat(body: str | None) -> str:
    """A text on one line, its blanks as single spaces."""
    return " ".join((body or "").split())


async def lines(
    session: AsyncSession, candidates: Sequence[Candidate]
) -> dict[tuple[Any, ...], Hit]:
    """What each candidate's line prints, read for the candidates alone.

    Keyed by the candidate's key; a candidate whose raw row is gone by
    the time it is read is simply not among them. A chunk is asked for by
    its video and its number, so a reader asks once for the candidates of
    every list it ranks — the console's one, the bot's eighteen.
    """
    posts = [
        candidate for candidate in candidates if candidate.platform == TELEGRAM
    ]
    found = [
        candidate for candidate in candidates if candidate.platform == YOUTUBE
    ]
    videos = {candidate.key[0] for candidate in found}
    chunks = {candidate.key for candidate in found if len(candidate.key) == 2}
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
                await session.execute(_CHUNK_LINES, {"chunks": sorted(chunks)})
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
                body = _flat(row.body)
                lines[candidate.key] = Hit(
                    platform=TELEGRAM,
                    channel=row.channel,
                    date=(row.date or "")[:10],
                    body_head=body[:TEXT_HEAD],
                    link=post_link(row.channel_id, row.msg_id, row.username),
                    score=candidate.score,
                    excerpt=body[:EXCERPT],
                    published_at=row.published_at,
                )
            continue
        video = video_rows.get((candidate.key[0],))
        if video is None:
            continue
        title = _flat(video.body)[:EXCERPT]
        if len(candidate.key) == 1:
            lines[candidate.key] = Hit(
                platform=YOUTUBE,
                channel=video.channel,
                date=(video.date or "")[:10],
                body_head=title[:TEXT_HEAD],
                link=video_link(video.video_id),
                score=candidate.score,
                title=title,
                excerpt=title,
                published_at=video.published_at,
            )
            continue
        chunk = chunk_rows.get(candidate.key)
        if chunk is not None:
            seconds = int(chunk.start_ms) // 1000
            body = _flat(chunk.body)
            lines[candidate.key] = Hit(
                platform=YOUTUBE,
                channel=video.channel,
                date=(video.date or "")[:10],
                body_head=body[:TEXT_HEAD],
                link=video_link(video.video_id, seconds),
                score=candidate.score,
                at=_clock(seconds),
                title=title,
                excerpt=body[:EXCERPT],
                published_at=video.published_at,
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
    since: datetime | None = None,
    until: datetime | None = None,
    lang: Lang = Lang.ALL,
) -> list[Hit]:
    """The sources' texts ranked against ``query``, best first.

    Within a range where one is given — the texts published at ``since``
    or after it and before ``until``, aware instants — and every text
    where none is. Within a language where one is given — the texts of
    the channels labelled with it — and every channel's where ``all`` is
    or none given; the two narrow one after the other.

    Empty when there is nothing to search — no vector made by the
    configured model in the sources asked for, none published within
    the range, or none of a channel of the language — which is a clean
    state, not an error.
    """
    vector = _decode(model.embed_query(query))
    async with database.session() as session:
        telegram: list[Candidate] = []
        youtube: list[Candidate] = []
        if source.telegram:
            scored = await _scored(session, _POSTS, vector, model_key)
            published = await _published_keys(
                session, _RAW_POSTS, since, until
            )
            if published is not None:
                scored = _narrowed(scored, published, columns=2)
            if lang is not Lang.ALL:
                scored = _narrowed(
                    scored,
                    await _of_language(session, _LABELLED_CHANNELS, lang),
                    columns=1,
                )
            telegram = _best(scored, TELEGRAM, top)
        if source.youtube:
            titles = await _scored(session, _VIDEOS, vector, model_key)
            summaries = await _scored(session, _SUMMARIES, vector, model_key)
            russian = await _scored(session, _SUMMARIES_RU, vector, model_key)
            chunks = await _scored(session, _CHUNKS, vector, model_key)
            # One set of videos for the four kinds: a video's day is
            # that of its publication, by whichever of its vectors it is
            # found, and its language is its channel's, by the same.
            published = await _published_keys(
                session, _RAW_VIDEOS, since, until
            )
            if published is not None:
                titles = _narrowed(titles, published, columns=1)
                summaries = _narrowed(summaries, published, columns=1)
                russian = _narrowed(russian, published, columns=1)
                chunks = _narrowed(chunks, published, columns=1)
            if lang is not Lang.ALL:
                labelled = await _of_language(session, _LABELLED_VIDEOS, lang)
                titles = _narrowed(titles, labelled, columns=1)
                summaries = _narrowed(summaries, labelled, columns=1)
                russian = _narrowed(russian, labelled, columns=1)
                chunks = _narrowed(chunks, labelled, columns=1)
            youtube = _youtube(
                _best(titles, YOUTUBE, top),
                _best(summaries, YOUTUBE, top),
                _best(russian, YOUTUBE, top),
                _best_chunks(chunks, top),
            )
        # Both lists are best first; the stable sort keeps Telegram ahead
        # of YouTube at a tie.
        candidates = sorted(
            telegram + youtube,
            key=lambda candidate: candidate.score,
            reverse=True,
        )[:top]
        found = await lines(session, candidates)
    return [
        found[candidate.key]
        for candidate in candidates
        if candidate.key in found
    ]
